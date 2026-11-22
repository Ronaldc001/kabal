"""XPS as a technique of an experiment or of a sample entry: the Experiment view's XPS card (Phase 14a; redesign of 2026-11-16).

One card shows one XPS **sample** (every file of it, ``core.xps.samples``), minimal, following ``docs/ui_style.md``::

    ┌ X-ray photoelectron spectroscopy (XPS)                                           [✎ Edit info]
    │ chips: Surface-only · B21 · V2S3 · Charged · 2.10 V · 2026-11-10 · XPS-0004 · 2 files
    │ region chips: [Survey] [Li 1s] [P 2p] [S 2p] [Cl 2p] [C 1s] [O 1s]
    │ stepper: (✓) Calibrate ── (2) Background ── (3) Fit ── (4) Quantify       (variant C: circles, titles, one-line summaries)
    │ one short help sentence for the step shown                                         [ⓘ How this step works]
    │ friendly status line
    │ ┌ SAMPLE       [Calibration: C 1s → 284.8 eV ✎]  moves all 8 regions by +0.75 eV   (the chip opens a small popover)
    │ └ THIS REGION  [S 2p from file 151 · PE 27 eV ▾]  [Calibrated | As measured]
    │ the step's own actions (one large primary button, outline buttons beside it)
    │ plot
    └ muted status line: what the calibration measured and the shift it applies

State, potential (± and the "check sign" hint), name, batch, composition and the project's check-sign threshold are edited in the
**Edit info** drawer (``ui/drawer.Drawer``, mounted by the app). The calibration popover holds the method, the preset, the peak region
(narrow regions only), the value and the preset manager. Every choice is stored with the sample entry at once; the points never change.
The view that hosts the section decides where the card sits; this module never knows about the app.
"""

from __future__ import annotations

import html
import logging
import math
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import panel as pn

from kabal.core.xps.background import ENDPOINT_AVG_POINTS, BackgroundResult, BackgroundSpec
from kabal.core.xps.background import METHOD_LABELS as BG_LABELS
from kabal.core.xps.calibration import DEFAULT_C1S_EV, REFERENCE_LABELS, Calibration, CalibrationResult
from kabal.core.xps.filename import CHECK_SIGN_BELOW_V, CHECK_SIGN_MAX_V
from kabal.core.xps.identify import NIST_XPS_LABEL, NIST_XPS_URL
from kabal.core.xps.model import STATE_LABELS
from kabal.core.xps.samples import SampleRegion, chosen_regions, joint_window_suggested, line_groups, region_key
from kabal.storage.catalog import CatalogManager
from kabal.storage.xps import XpsAcquisition, XpsStore, XpsStoreError
from kabal.ui.app_style import StyledPlotly
from kabal.ui.drawer import Drawer
from kabal.ui.style import ACCENT, BORDER, CARD_CONTAINER, COMPACT_CARD_MAX_PX, MUTED, SEGMENTED_CSS
from kabal.ui.xps_analysis_bar import AnalysisBar
from kabal.ui.xps_calibration_check import CalibrationCheck
from kabal.ui.xps_details import AcquisitionDetails
from kabal.ui.xps_fit_step import FitStep
from kabal.ui.xps_guide import StepState, status_html, step_state, stepper_items
from kabal.ui.xps_plots import build_region_figure
from kabal.ui.xps_profile_view import ProfileView
from kabal.ui.xps_quant_step import QuantStep
from kabal.ui.xps_stepper import Stepper
from kabal.ui.xrd_plots import message_figure
from kabal.ui.xrd_widgets import HIDE_FIELD_LABEL_CSS

logger = logging.getLogger(__name__)

PLOT_HEIGHT = 340
#: step ③ draws the residuals under the fit and a legend of the components: a taller plot
FIT_PLOT_HEIGHT = 470
DELETE_WORD = "yes"
CARD_STYLES = {
    "flex-direction": "column", "background": "#ffffff", "border": "1px solid #e3e1dc", "border-radius": "12px",
    "padding": "12px 16px 12px 16px", "box-sizing": "border-box", "overflow": "visible", "height": "auto",
    "min-width": "0", "flex-shrink": "0", "max-height": "none", "container-type": "inline-size", "container-name": CARD_CONTAINER,
}  # fmt: skip
AMBER_CSS = ":host input, :host select { background-color: #fef3c7 !important; border-color: #f59e0b !important; }"
AXIS_CALIBRATED = "Calibrated"
AXIS_MEASURED = "As measured"

#: the guided workflow (review of 2026-11-16): one short sentence per step, what it does and why
STEPS = ("① Calibrate", "② Background", "③ Fit", "④ Quantify")
STEP_HELP = {
    STEPS[0]: "Shift the energy axis so a known peak sits at its reference energy. This corrects charging; one shift moves every region "
    "of the sample.",
    STEPS[1]: "Remove the inelastic background under the peaks (Shirley by default), so peak areas measure the photoelectrons only.",
    STEPS[2]: "Describe each region as a sum of components (doublets for p, d and f levels) to separate the chemical states.",
    STEPS[3]: "Turn the component areas into fractions, and into atomic % with the sensitivity factors you enter.",
}
#: steps not built yet: their help line says when they come (all four built since 14d)
STEP_COMING: dict[str, str] = {}
#: a sample with surface spectra and a depth profile is ONE entry with two views (answer 1 of the 14e review)
VIEW_SURFACE = "Surface spectra"
VIEW_PROFILE = "Depth profile"
#: inside the Depth profile view: the guided steps on the template cycle, or the series over every cycle
PART_STEPS = "Guided steps on the template cycle"
PART_SERIES = "Series over the cycles"
#: kept for older imports of the name
VIEW_STEPS = VIEW_SURFACE
VIEW_WITH_BG = "Data + background"
VIEW_SUBTRACTED = "Subtracted"

#: header chips: small pale-navy pills; amber while a value comes from the name and is unconfirmed (``docs/ui_style.md``, Colour)
HEADER_CHIPS_CSS = f"""
.kx-chips {{ display: flex; flex-wrap: wrap; gap: 4px 6px; align-items: center; }}
.kx-chip {{ font-size: 12px; line-height: 20px; height: 20px; padding: 0 8px; border-radius: 10px; background: #edf1f6; color: {ACCENT};
  white-space: nowrap; }}
.kx-chip.kx-amber {{ background: #fef3c7; color: #7c4a03; }}
.kx-chip.kx-id {{ background: transparent; color: {MUTED}; padding: 0 2px; }}
"""
#: region chips: single choice, pills that wrap; the active one filled navy (the segment look of the style guide)
REGION_CHIPS_CSS = f"""
.bk-btn-group {{ display: flex !important; flex-wrap: wrap !important; gap: 4px !important; border-radius: 0 !important; overflow: visible !important; }}
.bk-btn-group .bk-btn, .bk-btn-group button {{
  flex: 0 0 auto !important; height: 28px !important; min-height: 28px !important; padding: 0 12px !important; border-radius: 14px !important;
  border: 1px solid {BORDER} !important; background: #ffffff !important; color: #3f4247 !important; font-size: 13px !important;
  font-weight: 600 !important; box-shadow: none !important; margin: 0 !important;
}}
.bk-btn-group .bk-btn:hover:not(.bk-active) {{ background: #f1f5f9 !important; }}
.bk-btn-group .bk-btn.bk-active {{ background: {ACCENT} !important; border-color: {ACCENT} !important; color: #ffffff !important; }}
"""
#: the one large primary action of a step (size L, 40 px; docs/ui_style.md "The guided XPS workflow")
LARGE_BUTTON_CSS = f"""
.bk-btn {{ height: 40px !important; min-height: 40px !important; font-size: 15px !important; font-weight: 700 !important;
  padding: 0 22px !important; border-radius: 8px !important; background: {ACCENT} !important; border: 1px solid {ACCENT} !important;
  color: #ffffff !important; box-shadow: 0 1px 2px rgba(15, 23, 42, 0.12) !important; }}
.bk-btn:hover:not(:disabled) {{ background: #2a4a75 !important; border-color: #2a4a75 !important; }}
.bk-btn:focus-visible {{ outline: 2px solid {ACCENT} !important; outline-offset: 2px !important; }}
.bk-btn:disabled {{ opacity: 0.45 !important; }}
"""
#: the ⓘ toggle: a small round text button
INFO_BUTTON_CSS = f"""
.bk-btn {{ height: 26px !important; min-height: 26px !important; padding: 0 10px !important; border-radius: 13px !important;
  font-size: 12.5px !important; color: {ACCENT} !important; background: #ffffff !important; border: 1px solid #c9ccd1 !important; }}
.bk-btn.bk-active {{ background: #edf1f6 !important; border-color: #edf1f6 !important; }}
"""
#: the calibration chip: a pill button with the active reference; amber when the calibration cannot be computed
CAL_CHIP_CSS = f"""
.bk-btn {{ height: 32px !important; min-height: 32px !important; padding: 0 14px !important; border-radius: 16px !important;
  background: #edf1f6 !important; color: {ACCENT} !important; border: 1px solid #edf1f6 !important; font-size: 13px !important;
  font-weight: 600 !important; box-shadow: none !important; white-space: nowrap !important; }}
.bk-btn:hover {{ background: #dfe6ee !important; }}
"""
CAL_CHIP_WARN_CSS = ".bk-btn { background: #fef3c7 !important; border-color: #fef3c7 !important; color: #7c4a03 !important; }"
#: the popover: a small floating card under the chip (out of the flow, so opening it moves nothing)
POPOVER_STYLES = {
    "position": "absolute", "top": "36px", "left": "0", "z-index": "30", "width": "400px", "max-width": "calc(100vw - 48px)",
    "background": "#ffffff", "border": "1px solid #e3e1dc", "border-radius": "8px", "box-shadow": "0 8px 24px rgba(15, 23, 42, 0.18)",
    "padding": "12px 16px", "box-sizing": "border-box", "max-height": "none",  # Panel caps a layout at 100 % of its parent
}  # fmt: skip
OUTLINE_BUTTON_CSS = """
.bk-btn { height: 32px !important; padding: 0 12px !important; font-size: 13px !important; font-weight: 600 !important; background: #ffffff !important;
  color: #1f3a5f !important; border: 1px solid #8a8f98 !important; border-radius: 6px !important; box-shadow: none !important; }
.bk-btn:hover { background: #f1f5f9 !important; }
"""
#: the left label of a row of the Sample / This region box: small caps, muted, one width so both rows' controls line up
BOX_LABEL = (
    "<span style='display:inline-block; font-size:12px; font-weight:600; letter-spacing:0.04em; text-transform:uppercase; "
    "color:#5b5e64; line-height:32px; white-space:nowrap;'>{}</span>"
)
BOX_LABEL_WIDTH = 104
CONTEXT_BOX_STYLES = {
    "border": "1px solid #e3e1dc", "border-radius": "8px", "padding": "8px 12px", "background": "#fcfcfb", "box-sizing": "border-box",
    "overflow": "visible", "gap": "8px",
}  # fmt: skip
#: the one help line under a fit (step ③ / ④): how to read the residual strip and its noise band
RESIDUAL_HELP = "A good fit: residual inside the band, no pattern, χ²/dof ≈ 1."
FORM_HEADING = "<div style='font-size:15px; font-weight:700; color:#1f3a5f; border-bottom:1px solid #e3e1dc; padding:0 0 4px 0; margin-top:16px;'>{}</div>"
HELP = "<div style='font-size:12px; line-height:1.35; color:#5b5e64; margin:0;'>{}</div>"
AMBER_NOTE = "<div style='font-size:12px; line-height:1.35; color:#92400e; margin:0;'>{}</div>"


def parse_ev(text: object) -> float | None:
    """A typed energy or potential (``"284,8"``, ``"284.8 eV"``, ``"−0.13 V"``) or ``None`` when the box is empty or holds no finite number."""
    s = str(text or "").strip().lower().removesuffix("ev").removesuffix("v").strip().replace(",", ".").replace("−", "-")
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


#: what a copy of a line shows next to its source in This region (``XpsStore.copy_status``)
STATUS_MARK = {"fitted": "✓ fitted", "fit outdated": "fit outdated", "background": "background"}


def copy_options(copies: list[SampleRegion]) -> dict[str, str]:
    """``{label: key}`` of the copies of one line: ``file 120 · PE 55 eV`` (``· region 4`` when a file holds the line twice)."""
    texts = [c.source_text for c in copies]
    return {(t if texts.count(t) == 1 else f"{t} · region {c.region_index}"): c.key for t, c in zip(texts, copies, strict=True)}


def region_options(regions: list[SampleRegion], survey: bool = True) -> dict[str, str]:
    """``{label: region key}`` of EVERY region of a sample (every file), the survey first, then each line with its copies together.
    A line held by more than one file (or measured twice) keeps every copy, told apart by its source: ``C 1s · file 120 · PE 55 eV``."""
    out: dict[str, str] = {}
    for line, copies in line_groups(regions).items():
        if line == "Survey" and not survey:
            continue
        if len(copies) == 1:
            out[line] = copies[0].key
        else:
            out.update({f"{line} · {label}": key for label, key in copy_options(copies).items()})
    return out


def regions_line_html(acq: XpsAcquisition, members: list[XpsAcquisition], regions: list[SampleRegion]) -> str:
    """``Sample B25_035V_Dch_01 (XPS-0001) · 2 files: 120, 151 · 8 regions: Survey, Li 1s, …`` (the files are in the tooltip)."""
    lines = list(line_groups(regions))
    files = ", ".join(html.escape(m.file_number or m.acq_id) for m in members)
    tip = html.escape(" · ".join(m.source_filename or m.acq_id for m in members), quote=True)
    n = len(lines)
    return (
        f"<div style='font-size:12px; color:#5b5e64;' title='{tip}'>Sample {html.escape(acq.name)} ({html.escape(acq.acq_id)}) · "
        f"{len(members)} file{'s' if len(members) != 1 else ''}: {files} · {n} region{'s' if n != 1 else ''}: "
        f"{', '.join(html.escape(x) for x in lines)}</div>"
    )


def calibration_chip_text(cal: Calibration, regions: list[SampleRegion]) -> str:
    """``Calibration: C 1s → 284.8 eV ✎`` (the line of the peak region, the value the peak is moved to)."""
    if cal.reference == "c1s":
        body = f"C 1s → {cal.reference_eV if cal.reference_eV is not None else DEFAULT_C1S_EV:g} eV"
    elif cal.reference in ("internal", "preset"):
        line = next((r.line for r in regions if r.key == cal.region_key), cal.preset_line or "peak")
        value = f"{cal.reference_eV:g} eV" if cal.reference_eV is not None else "… eV"
        body = f"{line} → {value}" + (" (preset)" if cal.reference == "preset" else "")
    elif cal.reference == "manual":
        body = f"shift {cal.manual_shift_eV if cal.manual_shift_eV is not None else 0:+g} eV"
    else:
        body = "none (as measured)"
    return f"Calibration: {body} ✎"


class XpsSection:
    """The XPS card of one experiment, or of one sample entry (a sample without an experiment)."""

    def __init__(
        self,
        get_catalog: Callable[[], CatalogManager | None],
        notify: Callable[[str, str], None] = lambda _lv, _m: None,
        library_changed: Callable[[], None] = lambda: None,
        card_width: str = "half",
        edit_shell: tuple[Drawer, pn.Column] | None = None,
        ticked: Callable[[], list[str]] = list,
    ) -> None:
        """``edit_shell``: an existing edit drawer and its (empty) body column, so the page can mount the drawer before this section
        is built (the lazy card of the Experiment view); the form is then put into that body."""
        self._get_catalog = get_catalog
        self._notify = notify
        self._library_changed = library_changed
        self.ticked = ticked
        self.experiment_id: str | None = None
        self.acquisitions: list[XpsAcquisition] = []
        self.regions: list[SampleRegion] = []
        self.members: list[XpsAcquisition] = []
        self.current_acq: str | None = None
        self.current_region: str | None = None  # a region key ``XPS-0003:2``
        self.last_result: CalibrationResult | None = None
        self._presets: list[Any] = []
        self._loading = False

        # ---------------------------------------------------------------------------------------------------------- header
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
        self.edit_btn = pn.widgets.Button(
            name="✎ Edit info", margin=0, css_classes=["kabal-xps-edit"], stylesheets=[OUTLINE_BUTTON_CSS],
            description="Edit the sample's name, batch, composition, state and potential",
        )  # fmt: skip
        #: Surface-only · B21 · V2S3 · Charged · 2.10 V · date · id (amber while read from the name and unconfirmed)
        self.header_chips = pn.pane.HTML(
            "", margin=(4, 0, 0, 0), stylesheets=[HEADER_CHIPS_CSS], css_classes=["kabal-xps-header-chips"], sizing_mode="stretch_width"
        )
        #: several entries linked to one experiment: which one is shown
        self.acq_select = pn.widgets.Select(name="Sample", options={}, width=260, margin=(8, 0, 0, 0), css_classes=["kabal-xps-acq"])

        # ---------------------------------------------------------------------------------------------------------- regions
        self.region_select = pn.widgets.RadioButtonGroup(
            name="Region", options=[], button_type="default", margin=(16, 0, 0, 0), stylesheets=[REGION_CHIPS_CSS],
            css_classes=["kabal-xps-region"], sizing_mode="stretch_width",
        )  # fmt: skip
        #: a line held by more than one file (or measured twice): which copy is used (stored with the sample); the "This region" row of
        #: the Sample / This region box. One copy: the same text, read-only.
        self.source_select = pn.widgets.Select(
            name="Copy in use", options={}, width=360, margin=0, css_classes=["kabal-xps-source"], stylesheets=[HIDE_FIELD_LABEL_CSS],
            align="center",
        )  # fmt: skip
        self.source_text = pn.pane.HTML("", margin=0, align="center", css_classes=["kabal-xps-source-text"])
        self.source_note = pn.pane.HTML("", margin=(0, 0, 0, 8), align="center", css_classes=["kabal-xps-source-label"])

        # ---------------------------------------------------------------------------------------------------------- steps
        #: variant C (chosen 2026-11-17): circles with the titles and a one-line summary beside them, joined by a line
        self.steps = Stepper(
            value=STEPS[0], items=stepper_items(STEPS, None), margin=0, sizing_mode="stretch_width", height=44,
            css_classes=["kabal-xps-steps"],
        )  # fmt: skip
        #: a plain layout around the stepper: hiding it hides the stepper (a ReactiveHTML model's own ``visible`` did not reach the page)
        self.steps_box = pn.Column(self.steps, margin=(16, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-xps-steps-box"])
        self.step_help = pn.pane.HTML("", margin=(0, 8, 0, 0), css_classes=["kabal-xps-step-help"], sizing_mode="stretch_width")
        # the guided workflow (D): one friendly status line, the longer explanations behind ⓘ
        self.guide: StepState | None = None
        self._step_guard = False
        self.step_status = pn.pane.HTML("", margin=(8, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-xps-step-status"])
        self.info_btn = pn.widgets.Toggle(
            name="ⓘ How this step works", value=False, margin=(0, 0, 0, 0), stylesheets=[INFO_BUTTON_CSS],
            css_classes=["kabal-xps-info"], width=170,
        )  # fmt: skip
        self.step_help_row = pn.Row(
            self.step_help, self.info_btn, margin=(12, 0, 0, 0), sizing_mode="stretch_width", styles={"align-items": "center"}
        )

        # ---- step 1: calibration (a chip that opens a small popover) and the axis toggle
        self.cal_chip = pn.widgets.Button(
            name="Calibration: none (as measured) ✎", margin=0, css_classes=["kabal-xps-cal-chip"], stylesheets=[CAL_CHIP_CSS],
        )  # fmt: skip
        self.axis_toggle = pn.widgets.RadioButtonGroup(
            name="Axis", options=[AXIS_CALIBRATED, AXIS_MEASURED], value=AXIS_CALIBRATED, button_type="default",
            margin=(0, 0, 0, 16), css_classes=["kabal-xps-axis"], align="center", stylesheets=[SEGMENTED_CSS],
        )  # fmt: skip
        sel = {"margin": (0, 8, 8, 0)}
        self.ref_select = pn.widgets.Select(
            name="Method", options={v: k for k, v in REFERENCE_LABELS.items()}, value="none", width=220, css_classes=["kabal-xps-ref"], **sel
        )
        #: a text box, not a number box: empty shows its placeholder (a number box showed "NaN" for no value; review of 2026-11-16)
        self.ref_value = pn.widgets.TextInput(
            name="Reference (eV)", value="", placeholder="BE of the peak, eV", width=130, css_classes=["kabal-xps-ref-value"], **sel
        )
        self.ref_region = pn.widgets.Select(name="Peak in region", options={}, width=220, css_classes=["kabal-xps-ref-region"], **sel)
        self.manual_shift = pn.widgets.FloatInput(
            name="Shift ΔE (eV)", value=0.0, step=0.05, width=130, css_classes=["kabal-xps-manual-shift"], **sel
        )
        self.preset_select = pn.widgets.Select(name="Preset", options={}, width=330, css_classes=["kabal-xps-preset"], **sel)
        self.cal_source = pn.pane.HTML("", margin=(0, 0, 8, 0), css_classes=["kabal-xps-cal-source"], sizing_mode="stretch_width")
        # ---- the project's calibration presets (the user's own references, each with its source; none is built in)
        self.preset_name = pn.widgets.TextInput(name="Name", placeholder="Cl 2p3/2 (LPSCl)", width=170, css_classes=["kabal-xps-preset-name"], **sel)
        self.preset_line = pn.widgets.TextInput(name="Element line", placeholder="Cl 2p", width=90, css_classes=["kabal-xps-preset-line"], **sel)
        self.preset_value = pn.widgets.TextInput(
            name="Reference BE (eV)", value="", placeholder="typed from your source", width=150, css_classes=["kabal-xps-preset-value"], **sel
        )
        self.preset_source = pn.widgets.TextInput(
            name="Source / citation", placeholder="paper, or own measurement …", width=330, css_classes=["kabal-xps-preset-source"], **sel
        )
        self.preset_save = pn.widgets.Button(name="Save preset", margin=(0, 8, 8, 0), css_classes=["kabal-xps-preset-save"], stylesheets=[OUTLINE_BUTTON_CSS])
        self.preset_delete_pick = pn.widgets.Select(name="Delete preset", options={}, width=180, css_classes=["kabal-xps-preset-del-pick"], **sel)
        self.preset_delete_confirm = pn.widgets.TextInput(name=f"Type {DELETE_WORD}", width=70, css_classes=["kabal-xps-preset-del-confirm"], **sel)
        self.preset_delete = pn.widgets.Button(
            name="Delete", margin=(22, 0, 8, 0), css_classes=["kabal-xps-preset-delete"],
            stylesheets=[OUTLINE_BUTTON_CSS + ".bk-btn { color: #b91c1c !important; }"],
        )  # fmt: skip
        self.preset_list = pn.pane.HTML("", margin=(0, 0, 8, 0), css_classes=["kabal-xps-preset-list"], sizing_mode="stretch_width")
        wrap = {"margin": 0, "align_items": "flex-end", "styles": {"flex-wrap": "wrap"}}
        self.preset_editor = pn.Column(
            pn.pane.HTML(FORM_HEADING.format("Calibration presets (project)"), margin=0, sizing_mode="stretch_width"),
            pn.pane.HTML(HELP.format("Your own references: a name, the element line, the binding energy and its source. The app ships none."),
                         margin=(4, 0, 8, 0), sizing_mode="stretch_width"),
            self.preset_list,
            pn.FlexBox(self.preset_name, self.preset_line, self.preset_value, self.preset_source, self.preset_save, **wrap),
            pn.FlexBox(self.preset_delete_pick, self.preset_delete_confirm, self.preset_delete, **wrap),
            visible=False, margin=0, sizing_mode="stretch_width", css_classes=["kabal-xps-preset-editor"],
        )  # fmt: skip
        self.presets_btn = pn.widgets.Button(
            name="Manage presets…", margin=(0, 8, 0, 0), css_classes=["kabal-xps-presets-btn"], stylesheets=[OUTLINE_BUTTON_CSS]
        )
        #: goes back to the calibration the sample had before its last change (also after "Calibrate all ticked samples" in Compare)
        self.cal_undo = pn.widgets.Button(
            name="↶ Undo last calibration", margin=(0, 8, 0, 0), visible=False, css_classes=["kabal-xps-cal-undo"], stylesheets=[OUTLINE_BUTTON_CSS]
        )
        self.popover_done = pn.widgets.Button(name="Done", margin=0, css_classes=["kabal-xps-cal-done"], stylesheets=[OUTLINE_BUTTON_CSS])
        self.cal_popover = pn.Column(
            pn.pane.HTML("<div style='font-size:14px; font-weight:700; color:#1f3a5f; margin-bottom:8px;'>Energy calibration</div>", margin=0),
            pn.FlexBox(self.ref_select, self.preset_select, self.ref_region, self.ref_value, self.manual_shift, **wrap),
            self.cal_source,
            pn.Row(self.presets_btn, self.cal_undo, pn.layout.HSpacer(), self.popover_done, margin=0, sizing_mode="stretch_width"),
            self.preset_editor,
            visible=False, margin=0, styles=dict(POPOVER_STYLES), css_classes=["kabal-xps-cal-popover"],
            stylesheets=[":host { height: auto !important; min-height: 0 !important; }"],
        )  # fmt: skip
        #: the template cycle of the depth profile (stored with the sample; answer 2 of the 14e review)
        self.template_select = pn.widgets.Select(
            name="Template cycle", options={}, width=180, margin=(0, 0, 0, 8), align="center", visible=False,
            css_classes=["kabal-xps-template-cycle"], stylesheets=[HIDE_FIELD_LABEL_CSS],
            description="The cycle the guided steps work on (its background and fit are the template of every cycle)",
        )  # fmt: skip
        self.template_label = pn.pane.HTML(
            f"<span style='font-size:12px; color:{MUTED}; margin-left:12px; white-space:nowrap;'>Template</span>", margin=0,
            align="center", visible=False,
        )  # fmt: skip
        # ---- the Sample / This region box (variant C): what applies to the whole sample, and to the region shown
        def box_label(text: str) -> pn.pane.HTML:
            return pn.pane.HTML(BOX_LABEL.format(text), width=BOX_LABEL_WIDTH, margin=0, align="center", css_classes=["kabal-xps-box-label"])

        #: the chip and its popover: the popover floats under the chip, out of the page flow
        self.cal_anchor = pn.Column(
            self.cal_chip, self.cal_popover, margin=0, css_classes=["kabal-xps-cal-anchor"], align="center",
            styles={"position": "relative", "overflow": "visible", "flex": "0 0 auto", "width": "fit-content"},
        )  # fmt: skip
        self.sample_scope = pn.pane.HTML("", margin=(0, 0, 0, 12), align="center", css_classes=["kabal-xps-sample-scope"])
        self.sample_row = pn.Row(
            box_label("Sample"), self.cal_anchor, self.sample_scope, margin=0, sizing_mode="stretch_width",
            css_classes=["kabal-xps-sample-row"], styles={"align-items": "center", "flex-wrap": "wrap", "overflow": "visible"},
        )  # fmt: skip
        self.region_row = pn.Row(
            box_label("This region"), self.source_text, self.source_select, self.source_note, self.template_label,
            self.template_select, self.axis_toggle, margin=0,
            sizing_mode="stretch_width", css_classes=["kabal-xps-region-row"], styles={"align-items": "center", "flex-wrap": "wrap"},
        )  # fmt: skip
        self.context_box = pn.Column(
            self.sample_row, self.region_row, margin=(16, 0, 0, 0), sizing_mode="stretch_width", styles=dict(CONTEXT_BOX_STYLES),
            css_classes=["kabal-xps-context"],
        )  # fmt: skip
        # 2026-11-21 (third round): Acquisition details, one row per file and region (collapsible, closed by default)
        self.details = AcquisitionDetails(self._details_rows)
        self.cal_primary = pn.widgets.Button(
            name="Calibrate…", button_type="primary", margin=(0, 16, 0, 0), stylesheets=[LARGE_BUTTON_CSS],
            css_classes=["kabal-xps-cal-primary"],
        )  # fmt: skip
        self.cal_skip = pn.widgets.Button(
            name="Continue as measured", margin=0, stylesheets=[OUTLINE_BUTTON_CSS], css_classes=["kabal-xps-cal-skip"],
            description="Keep the axis as measured (no calibration) and go on to the background",
        )  # fmt: skip
        #: 2026-11-22: the sample shown and the samples ticked in the Library, side by side (method, reference peak, FWHM, PE)
        self.cal_check = CalibrationCheck(self._check_rows)
        self.step_calibrate = pn.Column(
            pn.Row(self.cal_primary, self.cal_skip, margin=0, styles={"align-items": "center", "flex-wrap": "wrap"}),
            self.cal_check.panel,
            margin=(16, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-xps-step-calibrate"],
        )  # fmt: skip
        # ---- step 2: background (Phase 14b): method, range (on the axis shown), an optional split, data + background or subtracted
        self.bg_method = pn.widgets.RadioButtonGroup(
            name="Background", options=[BG_LABELS[m] for m in ("shirley", "tougaard", "linear", "none")], value=BG_LABELS["shirley"],
            button_type="default", margin=0, css_classes=["kabal-xps-bg-method"], stylesheets=[SEGMENTED_CSS],
        )  # fmt: skip
        self.bg_view = pn.widgets.RadioButtonGroup(
            name="Show", options=[VIEW_WITH_BG, VIEW_SUBTRACTED], value=VIEW_WITH_BG, button_type="default", margin=(0, 0, 0, 16),
            css_classes=["kabal-xps-bg-view"], stylesheets=[SEGMENTED_CSS],
        )  # fmt: skip
        bg_in = {"margin": (8, 8, 0, 0)}
        self.bg_lo = pn.widgets.TextInput(name="From (eV)", placeholder="auto", width=120, css_classes=["kabal-xps-bg-lo"], **bg_in)
        self.bg_hi = pn.widgets.TextInput(name="To (eV)", placeholder="auto", width=120, css_classes=["kabal-xps-bg-hi"], **bg_in)
        self.bg_split = pn.widgets.TextInput(
            name="Split at (eV)", placeholder="one background", width=130, css_classes=["kabal-xps-bg-split"], **bg_in
        )
        self.bg_avg = pn.widgets.IntInput(
            name="Average (points)", value=ENDPOINT_AVG_POINTS, start=1, end=50, width=120, css_classes=["kabal-xps-bg-avg"], **bg_in
        )
        self.bg_range_help = pn.pane.HTML(
            HELP.format(
                "Empty From / To: the ends sit at the lowest point on each side of the main peak (shown in grey); type a value to move "
                "one. Each end level is the mean of the points set in Average."
            ),
            margin=(4, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-xps-bg-help"],
        )  # fmt: skip
        self.bg_joint_note = pn.pane.HTML("", margin=(8, 0, 0, 0), css_classes=["kabal-xps-bg-joint"], sizing_mode="stretch_width")
        self.bg_line = pn.pane.HTML("", margin=(4, 0, 0, 0), css_classes=["kabal-xps-bg-line"], sizing_mode="stretch_width")
        # 2026-11-21 (third round): every narrow region of the sample at once, each over its own automatic range
        self.bg_all = pn.widgets.Button(
            name="Apply automatic Shirley to all regions", button_type="default", margin=(8, 8, 0, 0), stylesheets=[OUTLINE_BUTTON_CSS],
            css_classes=["kabal-xps-bg-all"],
        )  # fmt: skip
        self.bg_all_go = pn.widgets.Button(name="Replace them", button_type="warning", margin=(8, 8, 0, 0), visible=False,
                                           css_classes=["kabal-xps-bg-all-go"])  # fmt: skip
        self.bg_all_cancel = pn.widgets.Button(name="Cancel", button_type="light", margin=(8, 0, 0, 0), visible=False,
                                               css_classes=["kabal-xps-bg-all-cancel"])  # fmt: skip
        self.bg_all_note = pn.pane.HTML("", margin=(4, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-xps-bg-all-note"])
        self.bg_all.on_click(lambda _e: self._safe(self._on_bg_all))
        self.bg_all_go.on_click(lambda _e: self._safe(lambda: self._apply_bg_all()))
        self.bg_all_cancel.on_click(lambda _e: self._bg_all_ask(False))
        self.bg_next = pn.widgets.Button(
            name="Next: ③ Fit →", button_type="primary", margin=0, stylesheets=[LARGE_BUTTON_CSS], visible=False,
            css_classes=["kabal-xps-bg-next"],
        )  # fmt: skip
        self.bg_range_help.css_classes = [*self.bg_range_help.css_classes, "kabal-help"]
        self.step_background = pn.Column(
            pn.Row(self.bg_method, self.bg_view, margin=0, styles={"align-items": "center", "flex-wrap": "wrap"}),
            pn.FlexBox(self.bg_lo, self.bg_hi, self.bg_split, self.bg_avg, margin=0, align_items="flex-end", styles={"flex-wrap": "wrap"}),
            self.bg_range_help, self.bg_joint_note, self.bg_line,
            pn.Row(self.bg_all, self.bg_all_go, self.bg_all_cancel, margin=0, styles={"align-items": "center", "flex-wrap": "wrap"}),
            self.bg_all_note,
            margin=(16, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-xps-step-background"],
        )  # fmt: skip
        self.last_background: BackgroundResult | None = None
        # ---- step 3: fit (Phase 14c), its own module
        self._fit_shift = 0.0
        self.fit_step = FitStep(self)
        self.quant_step = QuantStep(self)
        # ---- depth profiles (Phase 14e): a view of the whole series, chosen here (shown only for a .pro entry)
        self._is_profile = False
        self._has_surface = True
        self.view_select = pn.widgets.RadioButtonGroup(
            name="View", options=[VIEW_SURFACE, VIEW_PROFILE], value=VIEW_SURFACE, button_type="default", margin=(16, 0, 0, 0),
            stylesheets=[SEGMENTED_CSS], css_classes=["kabal-xps-view"], visible=False,
        )  # fmt: skip
        self.part_select = pn.widgets.RadioButtonGroup(
            name="Profile part", options=[PART_STEPS, PART_SERIES], value=PART_SERIES, button_type="default", margin=(8, 0, 0, 0),
            stylesheets=[SEGMENTED_CSS], css_classes=["kabal-xps-profile-part"], visible=False,
        )  # fmt: skip
        self.profile_view = ProfileView(self)
        self.step_panel = pn.Column(self.step_calibrate, margin=0, sizing_mode="stretch_width", styles={"overflow": "visible"})

        # ---------------------------------------------------------------------------------------------------------- plot + status
        self.plot = StyledPlotly(
            None, style_group="experiment", style_kind="xps_region", style_label="XPS region", sizing_mode="stretch_both", margin=0,
            css_classes=["kabal-xps-card-plot"], config={"responsive": True, "scrollZoom": False, "displayModeBar": "hover", "displaylogo": False},
        )  # fmt: skip
        # "Place peak" (step ③): a click on the plot places a component there
        self.plot.param.watch(lambda e: self._safe(lambda: self.fit_step.on_plot_click(e.new)), "click_data")
        self.plot_box = pn.Column(
            self.plot, sizing_mode="stretch_width", height=PLOT_HEIGHT, margin=(16, 0, 0, 0),
            styles={"flex": "0 0 auto", "width": "100%", "overflow": "hidden"},
        )  # fmt: skip
        self.cal_line = pn.pane.HTML("", margin=(4, 0, 0, 0), css_classes=["kabal-xps-cal-line"], sizing_mode="stretch_width")
        #: how to read the residual strip and its ±2σ noise band (steps ③ and ④, when there is a fit)
        self.residual_help = pn.pane.HTML(
            f"<div style='font-size:12px; line-height:1.35; color:{MUTED};'>{html.escape(RESIDUAL_HELP)} The band is the expected "
            "counting noise (±2σ, σ ∝ √intensity, as in the weighted fit).</div>",
            margin=(4, 0, 0, 0), sizing_mode="stretch_width", visible=False, css_classes=["kabal-xps-residual-help"],
        )  # fmt: skip
        self.survey_peaks: list = []
        self.survey_note = pn.pane.HTML(
            f"<div style='font-size:12px; line-height:1.35; color:{MUTED};'>Peak labels: a peak inside one of this sample's narrow "
            "regions takes that region's line; other peaks show the nearest tabulated level of an element you measured (“S 2s?”) "
            "or “?” (hover for the candidates). Table: Elam, Ravel &amp; Sieber 2002, via XrayDB (public domain); element "
            "absorption edges, so a compound's peak can sit several eV away. Chemical-state energies: "
            f"<a href='{NIST_XPS_URL}' target='_blank' rel='noopener'>{NIST_XPS_LABEL}</a>.</div>",
            margin=(4, 0, 0, 0), sizing_mode="stretch_width", visible=False, css_classes=["kabal-xps-survey-note"],
        )  # fmt: skip

        # ---------------------------------------------------------------------------------------------------------- Edit info drawer
        self.name_input = pn.widgets.TextInput(name="Name", width=360, css_classes=["kabal-xps-name"], margin=(8, 0, 0, 0))
        self.batch_input = pn.widgets.TextInput(name="Batch", width=170, css_classes=["kabal-xps-batch"], margin=(8, 8, 0, 0))
        self.composition_input = pn.widgets.TextInput(
            name="Composition", placeholder="free text", width=180, css_classes=["kabal-xps-composition"], margin=(8, 0, 0, 0)
        )
        self.state_select = pn.widgets.Select(
            name="State", options={lbl: s for s, lbl in STATE_LABELS.items()}, value="unknown", width=170, css_classes=["kabal-xps-state"],
            margin=(8, 8, 0, 0),
        )  # fmt: skip
        self.pot_input = pn.widgets.TextInput(
            name="Potential E (V)", value="", placeholder="e.g. −0.13", width=120, css_classes=["kabal-xps-pot"], margin=(8, 4, 0, 0)
        )
        self.sign_btn = pn.widgets.Button(
            name="±", width=36, margin=(30, 0, 0, 0), css_classes=["kabal-xps-flip"], stylesheets=[OUTLINE_BUTTON_CSS],
            description="Flip the sign of the potential (a name may lack its minus: 013V for −0.13 V)",
        )  # fmt: skip
        self.sample_note = pn.pane.HTML("", margin=(8, 0, 0, 0), css_classes=["kabal-xps-sample-note"], sizing_mode="stretch_width")
        self.confirm_btn = pn.widgets.Button(
            name="✓ Confirm values read from the name", margin=(8, 0, 0, 0), css_classes=["kabal-xps-confirm"],
            stylesheets=[
                (
                    ".bk-btn { height: 32px !important; padding: 0 12px !important; font-size: 13px !important; font-weight: 600 !important; "
                    "background: #fef3c7 !important; color: #7c4a03 !important; border: 1px solid #d9a441 !important; border-radius: 6px !important; }"
                )
            ],
            description="Confirm the batch, state and potential read from the position / file name",
        )  # fmt: skip
        self.check_sign_below = pn.widgets.FloatInput(
            name="“check sign” below (V)", value=CHECK_SIGN_BELOW_V, start=0.01, end=CHECK_SIGN_MAX_V, step=0.05, width=170,
            css_classes=["kabal-xps-threshold"], margin=(8, 0, 0, 0),
        )  # fmt: skip
        self.regions_line = pn.pane.HTML("", margin=(8, 0, 0, 0), css_classes=["kabal-xps-regions-line"], sizing_mode="stretch_width")
        self.files_list = pn.pane.HTML("", margin=(4, 0, 0, 0), css_classes=["kabal-xps-files"], sizing_mode="stretch_width")
        # detach a file grouped by mistake (review of 2026-11-16): pick it, then confirm
        self.detach_select = pn.widgets.Select(
            name="File", options={}, width=220, margin=(8, 8, 0, 0), css_classes=["kabal-xps-detach-select"]
        )
        self.detach_btn = pn.widgets.Button(
            name="Detach file…", button_type="default", margin=(8, 0, 0, 0), css_classes=["kabal-xps-detach"], align="end"
        )
        self.detach_confirm = pn.widgets.Button(
            name="Detach", button_type="warning", margin=(4, 8, 0, 0), css_classes=["kabal-xps-detach-confirm"]
        )
        self.detach_cancel = pn.widgets.Button(name="Cancel", button_type="light", margin=(4, 0, 0, 0))
        self.detach_note = pn.pane.HTML("", margin=(4, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-xps-detach-note"])
        self.detach_ask = pn.Column(
            self.detach_note, pn.Row(self.detach_confirm, self.detach_cancel, margin=0), margin=0, visible=False,
            sizing_mode="stretch_width",
        )  # fmt: skip
        self.detach_help = pn.pane.HTML(
            HELP.format("A file grouped here by mistake becomes a sample entry of its own, with its regions."),
            margin=(4, 0, 0, 0), sizing_mode="stretch_width",
        )  # fmt: skip
        self.detach_row = pn.Column(
            pn.Row(self.detach_select, self.detach_btn, margin=0, styles={"align-items": "flex-end"}),
            self.detach_help, self.detach_ask, margin=0, sizing_mode="stretch_width", css_classes=["kabal-xps-detach-row"],
        )  # fmt: skip
        drawer_body = pn.Column(
            pn.pane.HTML(FORM_HEADING.format("Sample"), margin=0, sizing_mode="stretch_width"),
            self.name_input, pn.Row(self.batch_input, self.composition_input, margin=0),
            pn.pane.HTML(FORM_HEADING.format("Electrochemical state"), margin=0, sizing_mode="stretch_width"),
            pn.Row(self.state_select, self.pot_input, self.sign_btn, margin=0),
            self.sample_note, self.confirm_btn,
            pn.pane.HTML(FORM_HEADING.format("Project setting"), margin=0, sizing_mode="stretch_width"),
            self.check_sign_below,
            pn.pane.HTML(HELP.format("A discharged sample with 0 &lt; E &lt; this value is marked “check sign”: the minus may be missing "
                                     "from its name."), margin=(4, 0, 0, 0), sizing_mode="stretch_width"),
            pn.pane.HTML(FORM_HEADING.format("Files of this sample"), margin=0, sizing_mode="stretch_width"),
            self.regions_line, self.files_list, self.detach_row,
            margin=0, sizing_mode="stretch_width", css_classes=["kabal-xps-edit-form"],
        )  # fmt: skip
        if edit_shell is not None:
            self.edit_drawer, shell_body = edit_shell
            shell_body.css_classes = list(drawer_body.css_classes)
            shell_body.objects = list(drawer_body.objects)
        else:
            self.edit_drawer = Drawer("Edit XPS sample info", drawer_body, key="edit-xps")

        # ---------------------------------------------------------------------------------------------------------- the card
        header = pn.Row(
            self.title, self.edit_btn, sizing_mode="stretch_width", margin=0, css_classes=["kabal-plot-card-header"],
            styles={"align-items": "center", "min-height": "32px", "flex": "0 0 auto", "gap": "8px"},
        )  # fmt: skip
        #: named analyses (2026-11-21): which analysis of the sample the card shows and edits
        self.analysis_bar = AnalysisBar(self)
        #: round 1122g: the "Next" of steps ② and ③ at the bottom right of the step, under the plot (one place for both)
        self.step_footer = pn.Row(
            pn.layout.HSpacer(), self.bg_next, self.fit_step.next_btn, margin=(16, 0, 0, 0), sizing_mode="stretch_width",
            css_classes=["kabal-xps-step-footer"], styles={"align-items": "center"},
        )  # fmt: skip
        self.card = pn.Column(
            header, self.header_chips, self.analysis_bar.panel, self.acq_select, self.view_select, self.region_select, self.part_select, self.steps_box,
            self.step_help_row,
            self.step_status, self.context_box, self.details.panel, self.step_panel, self.plot_box, self.residual_help, self.step_footer, self.survey_note, self.cal_line,
            self.profile_view.panel,
            sizing_mode="stretch_width", css_classes=["kabal-xps-card"], visible=False, margin=0, styles=dict(CARD_STYLES),
        )  # fmt: skip
        self.set_card_width(card_width)

        self.acq_select.param.watch(self._on_acq, "value")
        self.region_select.param.watch(self._on_region, "value")
        self.source_select.param.watch(self._on_source, "value")
        self.steps.param.watch(lambda _e: self._show_step(redraw=True), "value")
        self.info_btn.param.watch(lambda _e: self._show_help(), "value")
        self.cal_primary.on_click(lambda _e: self._safe(self._on_cal_primary))
        self.cal_skip.on_click(lambda _e: self._safe(self.continue_as_measured))
        self.bg_next.on_click(lambda _e: self._safe(lambda: self.goto(2)))
        self.fit_step.bind_plot(self.plot)  # round 1122g: state colours follow "✎ Edit legend" and the Style panel
        self.quant_step.rsf_btn.stylesheets = [*self.quant_step.rsf_btn.stylesheets, LARGE_BUTTON_CSS]
        self.quant_step.rsf_btn.button_type = "primary"
        self.fit_step.next_btn.on_click(lambda _e: self._safe(lambda: self.goto(3)))
        self._help_panes = [self.bg_range_help, *self.fit_step.help_panes(), *self.quant_step.help_panes()]
        self._show_help()
        for w in (self.bg_method, self.bg_lo, self.bg_hi, self.bg_split, self.bg_avg):
            w.param.watch(self._on_background_edit, "value")
        self.bg_view.param.watch(lambda _e: self._safe(self._draw), "value")
        self.axis_toggle.param.watch(lambda _e: self._safe(self._draw), "value")
        self.view_select.param.watch(lambda _e: self._safe(self._apply_view), "value")
        self.part_select.param.watch(lambda _e: self._safe(self._apply_part), "value")
        self.template_select.param.watch(lambda e: self._safe(lambda: self._on_template(e)), "value")
        self.cal_chip.on_click(lambda _e: self._toggle_popover())
        self.popover_done.on_click(lambda _e: self._close_popover())
        self.presets_btn.on_click(lambda _e: setattr(self.preset_editor, "visible", not self.preset_editor.visible))
        self.cal_undo.on_click(lambda _e: self._safe(self._undo_calibration))
        self.edit_btn.on_click(lambda _e: self.edit_drawer.open())
        self.detach_btn.on_click(lambda _e: self._ask_detach())
        self.detach_cancel.on_click(lambda _e: setattr(self.detach_ask, "visible", False))
        self.detach_confirm.on_click(lambda _e: self._safe(self.detach_selected))
        self.preset_save.on_click(lambda _e: self._safe(self._save_preset))
        self.preset_delete.on_click(lambda _e: self._safe(self._delete_preset))
        for w in (self.ref_select, self.preset_select, self.ref_value, self.ref_region, self.manual_shift):
            w.param.watch(self._on_calibration_edit, "value")
        self.state_select.param.watch(self._on_state, "value")
        self.pot_input.param.watch(self._on_potential, "value")
        for w, field in ((self.name_input, "name"), (self.batch_input, "batch"), (self.composition_input, "composition")):
            w.param.watch(lambda e, f=field: self._on_text_field(f, e), "value")
        self.sign_btn.on_click(lambda _e: self._flip())
        self.confirm_btn.on_click(lambda _e: self._confirm())
        self.check_sign_below.param.watch(self._on_threshold, "value")
        self._show_step()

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
            # never shrunk by the sample pane: the card is as tall as its content (review of 2026-11-16)
            self.card.styles = {**CARD_STYLES, "flex": "0 0 auto", "width": "100%", "max-width": "1100px"}
        else:
            self.card.styles = {**CARD_STYLES, "flex": "0 0 calc(50% - 7px)", "width": "calc(50% - 7px)", "max-width": "calc(50% - 7px)"}

    # ------------------------------------------------------------------------------------------------------------ loading

    def set_experiment(self, experiment_id: str | None) -> bool:
        """Load the sample entries linked to an experiment; the card is shown only when there are some. Returns whether it is shown."""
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
        return self._set_acquisitions([acq] if acq else [], keep=acq.acq_id if acq else None)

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
        if not acqs:
            self.edit_drawer.close()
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
        self.details.refresh()
        self.cal_check.refresh()
        if self.source_select.visible and not self._loading:  # the copies' marks follow a new fit / background
            was = self._loading
            self._loading = True
            try:
                self._fill_region_chips()
            finally:
                self._loading = was
    def _in_use(self) -> dict[str, SampleRegion]:
        acq = self.acquisition
        return chosen_regions(self.regions, acq.region_choice if acq else {})

    def _load_acquisition(self) -> None:
        """Fill the region chips, the calibration popover and the Edit info drawer from the stored sample, then draw."""
        store, acq = self.store, self.acquisition
        if store is None or acq is None:
            return
        self.members = store.members(acq.acq_id)
        self._is_profile = store.is_profile(acq.acq_id)
        self._has_surface = store.has_surface(acq.acq_id)
        self._loading = True
        try:
            self.view_select.visible = self._is_profile and self._has_surface
            if not self._is_profile:
                self.view_select.value = VIEW_SURFACE
            elif not self._has_surface:
                self.view_select.value = VIEW_PROFILE
            if self._is_profile:
                info = store.profile_info(acq.acq_id)
                self.template_select.options = {f"{t}": i for i, t in enumerate(info["tick_labels"])}
                self.template_select.value = info["template_cycle"]
        finally:
            self._loading = False
        self.regions = store.sample_regions(acq.acq_id, self.scope)
        self._show_view_parts()
        in_use = self._in_use()
        keys = {r.key for r in self.regions}
        self._loading = True
        try:
            if self.current_region not in keys:
                if "C 1s" in in_use:
                    self.current_region = in_use["C 1s"].key
                else:
                    narrow = [r.key for r in in_use.values() if not r.is_survey]
                    self.current_region = narrow[0] if narrow else self.regions[0].key
            self._fill_region_chips()
            self.details.refresh()
            self.cal_check.refresh()
            # every NARROW region of every file of the sample can hold the reference peak (Cl 2p, S 2p, ...); never the survey, whose
            # coarse step and high pass energy do not locate a peak well enough (review of 2026-11-16)
            self.ref_region.options = region_options(self.regions, survey=False)
            if self.ref_region.value not in self.ref_region.options.values():
                self.ref_region.value = None
            self.regions_line.object = regions_line_html(acq, self.members, self.regions)
            self.files_list.object = self._files_html()
            others = {f"file {m.file_number or '?'} · {m.acq_id}": m.acq_id for m in self.members if not m.is_entry}
            self.detach_select.options = others
            if self.detach_select.value not in others.values():
                self.detach_select.value = next(iter(others.values()), None)
            self.detach_row.visible = bool(others)
            self.detach_ask.visible = False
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
            self.name_input.value = acq.name
            self.batch_input.value = acq.batch or ""
            self.composition_input.value = acq.composition or ""
            self.state_select.value = acq.state or "unknown"
            self.pot_input.value = ev_text(acq.potential_V)
            self.check_sign_below.value = store.check_sign_threshold()
        finally:
            self._loading = False
        self.edit_drawer.set_subtitle(f"{acq.name} · {acq.acq_id}")
        self.analysis_bar.refresh()
        self._show_controls()
        self._paint_sample()
        self._draw()

    def _fill_region_chips(self) -> None:
        """One chip per line (survey first). The "This region" row names the copy shown (``S 2p from file 151 · PE 27 eV``): a selector
        when the line is held by more than one file (or measured twice), plain text otherwise."""
        groups = line_groups(self.regions)
        current = next((r for r in self.regions if r.key == self.current_region), None)
        self.region_select.value = None  # the pill highlight follows the INDEX of the value: reset it when the options change
        self.region_select.options = list(groups)
        self.region_select.value = current.line if current else None
        copies = groups.get(current.line, []) if current else []
        several = len(copies) > 1
        self.source_select.visible = several
        self.source_text.visible = not several
        if current is None:
            self.source_text.object, self.source_note.object = "", ""
            return
        if several:  # 2026-11-21 (second round): each copy says what was done on it; the copy chosen is the one Quantify uses
            status = self._copy_status(copies)
            self.source_select.options = {
                f"{current.line} from {label}" + (f" · {STATUS_MARK.get(status[key], status[key])}" if status.get(key) else ""): key
                for label, key in copy_options(copies).items()
            }  # fmt: skip
            self.source_select.value = current.key
            where = "files" if len({c.acq_id for c in copies}) > 1 else "regions of one file"
            self.source_note.object = (
                f"<span style='font-size:12px; color:{MUTED}; white-space:nowrap;'>in {len(copies)} {where} · "
                f"<b>Quantify uses the copy chosen</b> (by default the lowest pass energy)</span>"
            )
        else:
            self.source_text.object = (
                f"<span style='font-size:13px; line-height:32px; color:#3f4247; white-space:nowrap;'><b style='color:{ACCENT};'>"
                f"{html.escape(current.line)}</b> from {html.escape(current.source_text)}</span>"
            )
            self.source_note.object = ""
        in_profile = self.scope == "profile"
        self.template_label.visible = self.template_select.visible = in_profile

    def _check_rows(self) -> tuple[list, dict]:
        """The Calibration check of the sample shown (first) and the samples ticked in the Library."""
        store, acq = self.store, self.acquisition
        if store is None or acq is None:
            return [], {}
        return store.calibration_check([acq.acq_id, *[x for x in (self.ticked() or []) if x != acq.acq_id]])

    def _details_rows(self) -> list[dict[str, Any]]:
        store, acq = self.store, self.acquisition
        return store.acquisition_details(acq.acq_id) if store is not None and acq is not None else []

    def _copy_status(self, copies: list[SampleRegion]) -> dict[str, str]:
        store, acq = self.store, self.acquisition
        if store is None or acq is None:
            return {}
        out = {}
        for c in copies:
            try:
                out[c.key] = store.copy_status(acq.acq_id, c.key)
            except Exception:  # a status is never worth breaking the selector; logged
                logger.exception("XPS: the status of the copy %s could not be read", c.key)
                out[c.key] = ""
        return out

    def _files_html(self) -> str:
        rows = "".join(
            f"<tr><td style='padding:2px 8px 2px 0;'>{html.escape(m.file_number or '—')}</td>"
            f"<td style='padding:2px 8px 2px 0; color:#5b5e64;'>{html.escape(m.acq_id)}</td>"
            f"<td style='padding:2px 0; word-break:break-all;'>{html.escape(m.source_filename or '?')}</td></tr>"
            for m in self.members
        )
        return f"<table style='font-size:12px; border-collapse:collapse;'>{rows}</table>"

    def _ask_detach(self) -> None:
        acq_id = self.detach_select.value
        member = next((m for m in self.members if m.acq_id == acq_id), None)
        if member is None:
            return
        n = sum(1 for r in self.regions if r.acq_id == acq_id)
        self.detach_note.object = HELP.format(
            f"File {html.escape(member.file_number or '?')} ({html.escape(member.source_filename or acq_id)}) leaves this sample with its "
            f"{n} region{'s' if n != 1 else ''} and becomes a sample entry of its own, uncalibrated. Its background choices here are "
            "dropped. To group it again, delete that entry and import the file again."
        )
        self.detach_ask.visible = True

    def detach_selected(self) -> None:
        """Detach the file chosen in the drawer (after the confirm button)."""
        store, acq = self.store, self.acquisition
        acq_id = self.detach_select.value
        if store is None or acq is None or not acq_id:
            return
        detached = store.detach_file(acq_id)
        self.detach_ask.visible = False
        self._refresh_record()
        self.current_region = None
        self._load_acquisition()
        self._library_changed()
        self._notify("success", f"File {detached.file_number or acq_id} is now the sample entry {detached.acq_id} ({detached.name}).")

    # ------------------------------------------------------------------------------------------------------------ events

    def _on_acq(self, event: Any) -> None:
        if self._loading or not event.new:
            return
        self.current_acq = event.new
        self.current_region = None
        self._safe(self._load_acquisition)

    def _on_region(self, event: Any) -> None:
        """A region chip: show the copy of that line in use."""
        if self._loading or event.new is None:
            return
        copy = self._in_use().get(str(event.new))
        if copy is None:
            return
        self.current_region = copy.key
        self._loading = True
        try:
            self._fill_region_chips()
        finally:
            self._loading = False
        self._safe(self._draw)

    def _on_source(self, event: Any) -> None:
        """The user chooses which copy of a line is used: stored with the sample (C 1s calibration and, later, fitting use it)."""
        if self._loading or not event.new:
            return

        def _do() -> None:
            store, acq = self.store, self.acquisition
            region = next((r for r in self.regions if r.key == event.new), None)
            if store is None or acq is None or region is None:
                return
            store.set_region_choice(acq.acq_id, region.line, region.key)
            self.current_region = region.key  # before the refresh: it rewrites the copy selector from the region shown
            self._refresh_record()
            self._draw()

        self._safe(_do)

    # ------------------------------------------------------------------------------------------------------------ the guide (D)

    def _guide_state(self) -> StepState | None:
        store, acq, key = self.store, self.acquisition, self.current_region
        if store is None or acq is None or key is None:
            return None
        try:
            return step_state(store, acq.acq_id, key)
        except XpsStoreError:
            return None

    def refresh_guide(self) -> None:
        """The stepper (✓, summaries, locks) and the status line of the step shown."""
        state = self._guide_state()
        self.guide = state
        items = stepper_items(STEPS, state)
        if items != self.steps.items:
            self.steps.items = items
        if state is None:
            self.step_status.object = ""
            return
        i = STEPS.index(self.steps.value)
        self.step_status.object = status_html(state, i)
        if i == 0:
            self.cal_primary.name = "Next: ② Background →" if state.done[0] else "Calibrate…"
            self.cal_skip.visible = not state.done[0]
        self.bg_next.disabled = not state.done[1]
        self.bg_next.visible = i == 1
        self.fit_step.next_btn.visible = i == 2 and state.done[2]

    def goto(self, i: int) -> None:
        self.steps.value = STEPS[i]

    def _on_cal_primary(self) -> None:
        if self.guide is not None and self.guide.done[0]:
            self.goto(1)
        else:
            self._toggle_popover()

    def continue_as_measured(self) -> None:
        """Step ①: keep the axis as measured (a sample setting) and go on to ② Background."""
        store, acq = self.store, self.acquisition
        if store is None or acq is None:
            return
        store.set_sample_setting(acq.acq_id, "calibration_skipped", True)
        self._refresh_record()
        self._close_popover()
        self.refresh_guide()
        self.goto(1)

    def _show_help(self) -> None:
        for pane in self._help_panes:
            pane.visible = bool(self.info_btn.value)
        self.info_btn.name = "ⓘ Hide explanations" if self.info_btn.value else "ⓘ How this step works"

    def _show_step(self, redraw: bool = False) -> None:
        if self._step_guard:
            return
        step = self.steps.value
        state = self._guide_state()
        i = STEPS.index(step)
        if state is not None and not state.unlocked(i):  # a locked step: back to the first open one, and say why
            target = STEPS[state.first_open()]
            missing = STEPS[next(k for k in range(i) if not state.done[k])]
            self._notify("info", f"{step} opens once {missing} is done.")
            self._step_guard = True
            try:
                self.steps.value = target
            finally:
                self._step_guard = False
            step = target
        coming = STEP_COMING.get(step)
        self.step_help.object = (
            f"<div style='font-size:13px; line-height:1.4; color:{MUTED};'>{html.escape(STEP_HELP[step])}"
            + (f" <span style='color:#7c4a03;'>Coming in step {coming}.</span>" if coming else "")
            + "</div>"
        )
        if step == STEPS[0]:
            self.step_panel.objects = [self.step_calibrate]
        elif step == STEPS[1]:
            self.step_panel.objects = [self.step_background]
            self._close_popover()
        elif step == STEPS[2]:
            self.step_panel.objects = [self.fit_step.panel]
            self._close_popover()
        else:
            self.step_panel.objects = [self.quant_step.panel]
            self._close_popover()
        self.plot_box.height = FIT_PLOT_HEIGHT if step in (STEPS[2], STEPS[3]) else PLOT_HEIGHT
        self.bg_next.visible = step == STEPS[1]
        if step != STEPS[2]:
            self.fit_step.next_btn.visible = False
        if redraw and self.acquisition is not None:
            self._safe(self._draw)  # the background shows from step 2 on

    def _toggle_popover(self) -> None:
        self.cal_popover.visible = not self.cal_popover.visible

    def _close_popover(self) -> None:
        self.cal_popover.visible = False
        self.preset_editor.visible = False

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
                return Calibration("preset")  # no preset chosen: the status line says so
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
                        opts = self.ref_region.options.values()
                        self.ref_region.value = self.current_region if self.current_region in opts else next(iter(opts))
            finally:
                self._loading = False
        if self.ref_select.value == "preset" and event.obj in (self.ref_select, self.preset_select):
            self._match_preset_region()
        self._show_controls()
        self._safe(self.save_calibration)

    def _match_preset_region(self) -> None:
        """Point the region selector at the region of the preset's line in use (the user can change it, e.g. to another copy)."""
        from kabal.core.xps.presets import matching_region

        preset = next((p for p in self._presets if p.preset_id == self.preset_select.value), None)
        if preset is None:
            return
        in_use = {r.key for r in self._in_use().values()}
        ordered = [r for r in self.regions if r.key in in_use] + [r for r in self.regions if r.key not in in_use]
        idx = matching_region(preset, [(r.key, r.name, r.atomic_number) for r in ordered if not r.is_survey])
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
        for w in (self.preset_name, self.preset_line, self.preset_source, self.preset_value):
            w.value = ""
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

    def _undo_calibration(self) -> None:
        """Back to the calibration the sample had before its last change; the popover and the plots follow."""
        store, acq = self.store, self.acquisition
        if store is None or acq is None:
            return
        store.undo_calibration(acq.acq_id)
        self._refresh_record()
        self._load_acquisition()
        self._notify("info", f"Calibration of {acq.name} restored: {store.calibration_label(store.require(acq.acq_id).calibration)}.")

    def save_calibration(self) -> None:
        """Store the calibration of the widgets with the sample entry and redraw."""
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

    # ---- sample values (Edit info drawer)

    def _on_state(self, event: Any) -> None:
        if self._loading:
            return
        self._safe(lambda: self._update(state=event.new))

    def _on_potential(self, event: Any) -> None:
        if self._loading:
            return
        text = str(event.new or "").strip()
        value = parse_ev(text)
        if text and value is None:
            self._notify("error", "The potential must be a number of volts (e.g. −0.13).")
            return
        self._safe(lambda: self._update(potential_V=value))

    def _on_text_field(self, field: str, event: Any) -> None:
        if self._loading:
            return
        self._safe(lambda: self._update(**{field: event.new}))

    def _flip(self) -> None:
        v = parse_ev(self.pot_input.value)
        if v is not None:
            self.pot_input.value = ev_text(-v)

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
        """The header chips and the drawer's amber marks / hints from the stored sample."""
        acq, store = self.acquisition, self.store
        if acq is None or store is None:
            return
        pending = acq.unconfirmed_tokens
        self.state_select.stylesheets = [AMBER_CSS] if "state" in pending else []
        self.pot_input.stylesheets = [AMBER_CSS] if "potential" in pending else []
        self.batch_input.stylesheets = [AMBER_CSS] if "batch" in pending else []
        self.composition_input.stylesheets = [AMBER_CSS] if "composition" in pending else []
        self.confirm_btn.visible = bool(pending)
        check = store.needs_sign_check(acq)
        amber = "<div style='font-size:12px; line-height:1.4; color:#7c4a03;'>{}</div>"
        kind = store.kind_label(acq.acq_id)
        bits = [f"<div style='font-size:12px; color:#5b5e64;'>{html.escape(kind)} sample</div>"]
        if pending:
            bits.append(amber.format(f"Values from name, unconfirmed: {html.escape(', '.join(sorted(pending)))}. Confirm or change them above."))
        if check:
            bits.append(
                amber.format("<b class='kabal-xps-check-sign'>check sign</b>: discharged with a small positive potential; the minus may "
                             "be missing from the name. Use ± to flip the sign.")
            )  # fmt: skip
        self.sample_note.object = "".join(bits)

        def chip(text: str, key: str | None = None, extra: str = "", tip: str = "") -> str:
            amber = " kx-amber" if key is not None and key in pending else ""
            title = tip or ("Read from the name, not confirmed: Edit info to confirm or change it" if amber else "")
            return f"<span class='kx-chip{amber}{extra}' title='{html.escape(title, quote=True)}'>{html.escape(text)}</span>"

        chips = [chip(kind, tip="Surface-only = no sputtering; sputtered = a depth profile; both = one position measured both ways")]
        if acq.batch:
            chips.append(chip(acq.batch, "batch"))
        if acq.composition:
            chips.append(chip(acq.composition, "composition"))
        chips.append(chip(acq.state_label, "state") if acq.state else chip("State unknown", extra=" kx-amber"))
        if acq.potential_V is not None:
            chips.append(chip(f"{acq.potential_V:.2f} V".replace("-", "−"), "potential"))
        if check:
            chips.append(
                chip("check sign", extra=" kx-amber kabal-xps-check-sign",
                     tip="A discharged sample with a small positive potential: the minus may be missing from the name (Edit info → ±).")
            )  # fmt: skip
        if acq.acquired_date:
            chips.append(chip(acq.acquired_date))
        n = len(self.members)
        files = ", ".join(m.file_number or m.acq_id for m in self.members)
        chips.append(chip(f"{acq.acq_id}" + (f" · {n} files" if n > 1 else ""), extra=" kx-id", tip=f"Files: {files}"))
        self.header_chips.object = f"<div class='kx-chips'>{''.join(chips)}</div>"

    # ------------------------------------------------------------------------------------------------------------ drawing

    def _draw(self) -> None:
        store, acq = self.store, self.acquisition
        if store is None or acq is None or self.current_region is None:
            self.plot.object = message_figure("No XPS sample")
            return
        region = next((r for r in self.regions if r.key == self.current_region), None)
        if region is None:
            self.plot.object = message_figure("Choose a region")
            return
        result = store.region_calibration(acq.acq_id, region.key)
        self.last_result = result
        be, y = store.key_data(region.key, store.key_cycle(acq.acq_id, region.key))
        calibrated = self.axis_toggle.value == AXIS_CALIBRATED
        shift = result.shift_eV if result.ok else 0.0
        marker = None
        cal = acq.calibration
        if result.measured_eV is not None and result.reference_region == region.key:
            marker = result.measured_eV + (shift if calibrated else 0.0)
        pe = f" · pass energy {region.pass_energy_eV:g} eV" if region.pass_energy_eV else ""
        src = f" · file {region.source}" if len(self.members) > 1 else ""
        note = cal.label if (calibrated and cal.reference != "none" and result.ok) else None
        background, bg_label, subtract = None, "Background", False
        self.survey_note.visible = False
        if self.profile_mode:  # Phase 14e: the series instead of the guided steps
            self.profile_view.draw()
        elif self.steps.value in (STEPS[2], STEPS[3]):  # steps 3 and 4: the fit on the data minus the background
            title = f"{region.line} · {acq.name}{src}{pe}"
            self.plot.object = self.fit_step.figure(title, shift, calibrated, note)
            if self.steps.value == STEPS[3]:
                self.quant_step.refresh()
        elif self.steps.value != STEPS[0]:  # the background shows from step 2 on
            spec = store.background_spec(acq.acq_id, region.key)
            bg = store.background_result(acq.acq_id, region.key)
            self.last_background = bg
            self._fill_background(spec, region, shift if calibrated else 0.0, bg)
            self.bg_line.object = (
                f"<div style='font-size:12.5px; color:{'#5b5e64' if bg.ok else '#b45309'};'>"
                f"{html.escape(bg.text(shift if calibrated else 0.0))}</div>"  # on the axis shown, as the From / To fields
            )
            if bg.ok and spec.method != "none":
                background, bg_label = bg.background, f"{spec.label} background"
                subtract = self.bg_view.value == VIEW_SUBTRACTED
        if not self.profile_mode and self.steps.value not in (STEPS[2], STEPS[3]):
            labels = None
            self.survey_peaks = []
            self.survey_note.visible = region.is_survey
            if region.is_survey:  # element + line on the survey peaks (E): the axis shown
                self.survey_peaks = store.survey_labels(acq.acq_id, region.key, shift if calibrated else 0.0)
                labels = [(p.energy_eV, p.label, p.hover) for p in self.survey_peaks]
            self.plot.object = build_region_figure(
                be, y, f"{region.line} · {acq.name}{src}{pe}", shift, calibrated, marker, note, background, bg_label, subtract,
                labels, store.hover_info(acq.acq_id, be),  # identification on hover only (answer of 2026-11-17, C)
            )
        self.cal_chip.name = calibration_chip_text(cal, self.regions)
        prev = store.previous_calibration(acq.acq_id)
        self.cal_undo.visible = prev is not None
        if prev is not None:
            self.cal_undo.description = f"Go back to: {store.calibration_label(prev)}"
        self.cal_chip.stylesheets = [CAL_CHIP_CSS] + ([] if result.ok else [CAL_CHIP_WARN_CSS])
        self.cal_source.object = self._source_html(cal)
        self.sample_scope.object = self._scope_html(cal, result)
        self.residual_help.visible = (
            not self.profile_mode and self.steps.value in (STEPS[2], STEPS[3]) and bool(self.fit_step.model.components)
        )
        color = "#15803d" if result.ok else "#b45309"
        axis_note = "" if calibrated or cal.reference == "none" else " (plot shows the axis as measured)"
        scope = "every region of the sample" + (f" ({len(self.members)} files)" if len(self.members) > 1 else "")
        self.cal_line.object = (
            f"<div class='kabal-card-footer' style='font-size:12.5px; color:{color};'>{html.escape(result.message)}{axis_note}"
            f"<span style='color:#64748b;'> · applies to {scope}</span></div>"
        )
        self.refresh_guide()

    @property
    def profile_mode(self) -> bool:
        """The series over the cycles of the depth profile is shown (Phase 14e)."""
        return self.scope == "profile" and self.part_select.value == PART_SERIES

    @property
    def scope(self) -> str:
        """``profile`` in the Depth profile view (or for a profile-only entry), else ``surface``."""
        if not self._is_profile:
            return "surface"
        if not self._has_surface:
            return "profile"
        return "profile" if self.view_select.value == VIEW_PROFILE else "surface"

    def _show_view_parts(self) -> None:
        """Guided steps or the series: the region pills and the Sample / This region box stay; the rest is one or the other."""
        profile = self.profile_mode
        self.part_select.visible = self.scope == "profile"
        for part in (self.steps_box, self.step_help_row, self.step_status, self.step_panel, self.plot_box, self.cal_line, self.step_footer):
            part.visible = not profile
        if profile:
            self.residual_help.visible = False
            self.survey_note.visible = False
            self._close_popover()
        self.profile_view.panel.visible = profile

    def _apply_view(self) -> None:
        """Surface spectra / Depth profile: other regions (each view has its own region pills)."""
        if self._loading:
            return
        self.current_region = None
        self._load_acquisition()

    def _apply_part(self) -> None:
        if self._loading:
            return
        self._show_view_parts()
        self._draw()

    def _on_template(self, event: Any) -> None:
        """A new template cycle: stored with the sample; the fits of the profile regions become outdated (they were made on the old
        cycle) and the plots show the new cycle."""
        store, acq = self.store, self.acquisition
        if self._loading or store is None or acq is None or event.new is None:
            return
        store.set_template_cycle(acq.acq_id, int(event.new))
        self._refresh_record()
        self._draw()

    def _scope_html(self, cal: Calibration, result: CalibrationResult) -> str:
        """Beside the calibration chip: what the one shift of the sample does ("moves all 8 regions by +0.75 eV")."""
        n = len(self.regions)
        files = len(self.members)
        where = f"all {n} region{'s' if n != 1 else ''}" + (f" in {files} files" if files > 1 else "")
        if cal.reference == "none":
            skipped = bool(self.acquisition and self.acquisition.sample_settings.get("calibration_skipped"))
            text, color = (f"{where} kept as measured", MUTED) if skipped else ("binding energies as measured", MUTED)
        elif result.ok:
            text, color = f"moves {where} by {result.shift_eV:+.2f} eV".replace("-", "−"), MUTED
        else:
            text, color = "no shift: open the chip to finish the calibration", "#b45309"
        return f"<span style='font-size:13px; line-height:32px; color:{color}; white-space:nowrap;'>{html.escape(text)}</span>"

    def _fill_background(self, spec: BackgroundSpec, region: SampleRegion, shown_shift: float, result: BackgroundResult) -> None:
        """The background widgets of the region shown; energies on the axis shown (stored as measured). An empty end shows the
        automatic value as its placeholder."""
        self._bg_shift = shown_shift
        self._loading = True
        try:
            self.bg_method.value = BG_LABELS.get(spec.method, BG_LABELS["shirley"])
            for w, v in ((self.bg_lo, spec.lo_eV), (self.bg_hi, spec.hi_eV), (self.bg_split, spec.split_eV)):
                w.value = ev_text(None if v is None else round(v + shown_shift, 3))
            for w, auto, v in ((self.bg_lo, result.lo_auto, result.lo_eV), (self.bg_hi, result.hi_auto, result.hi_eV)):
                w.placeholder = f"auto · {v + shown_shift:.2f}" if (auto and v is not None) else "auto"
            self.bg_avg.value = int(spec.avg_points)
        finally:
            self._loading = False
        if joint_window_suggested(region, self.regions):
            others = sorted(r.width_eV for r in self.regions if not r.is_survey and r.key != region.key)
            self.bg_joint_note.object = HELP.format(
                f"Wide {html.escape(region.line)} window ({region.width_eV:.0f} eV; the other narrow windows {others[len(others) // 2]:.0f} eV): "
                "it may hold V 2p too. One joint background covers the whole window; type a split energy for two backgrounds."
            )
        else:
            self.bg_joint_note.object = ""

    def _on_background_edit(self, event: Any) -> None:
        if self._loading:
            return

        def _do() -> None:
            store, acq = self.store, self.acquisition
            if store is None or acq is None or self.current_region is None:
                return
            shift = getattr(self, "_bg_shift", 0.0)
            values = {}
            for name, w in (("lo_eV", self.bg_lo), ("hi_eV", self.bg_hi), ("split_eV", self.bg_split)):
                text = str(w.value or "").strip()
                v = parse_ev(text)
                if text and v is None:
                    raise XpsStoreError(f"{w.name}: type a number of eV, or leave it empty.")
                values[name] = None if v is None else v - shift
            method = next(m for m, lbl in BG_LABELS.items() if lbl == self.bg_method.value)
            old = store.background_spec(acq.acq_id, self.current_region)
            avg = int(self.bg_avg.value or ENDPOINT_AVG_POINTS)
            store.set_background(acq.acq_id, self.current_region, replace(old, method=method, avg_points=avg, **values))
            self._refresh_record()
            self._draw()

        self._safe(_do)

    def _bg_all_ask(self, ask: bool, text: str = "") -> None:
        self.bg_all_go.visible = self.bg_all_cancel.visible = ask
        self.bg_all.disabled = ask
        self.bg_all_note.object = text

    def _on_bg_all(self) -> None:
        """"Apply automatic Shirley to all regions": asks first when some region holds a background the user set."""
        store, acq = self.store, self.acquisition
        if store is None or acq is None:
            return
        custom = store.custom_backgrounds(acq.acq_id)
        if custom:
            names = ", ".join(self._region_name(k) for k in custom)
            self._bg_all_ask(True, AMBER_NOTE.format(html.escape(f"Replace the backgrounds you set on {names} with the automatic Shirley?")))
            return
        self._apply_bg_all()

    def _region_name(self, key: str) -> str:
        r = next((x for x in self.regions if x.key == key), None)
        if r is None:
            return key
        several = sum(1 for x in self.regions if x.line == r.line) > 1
        return f"{r.line} ({r.source_text})" if several else r.line

    def _apply_bg_all(self) -> None:
        store, acq = self.store, self.acquisition
        if store is None or acq is None:
            return
        results = store.apply_auto_shirley(acq.acq_id)
        self._bg_all_ask(False)
        failed = [(k, msg) for k, msg in results if msg]
        fitted = [k for k, _m in results if store.fit_status(acq.acq_id, k)[1] is not None]
        bits = [f"Automatic Shirley set on {len(results)} region{'s' if len(results) != 1 else ''}, each over its own range."]
        if fitted:
            bits.append(f"Fits made before ({', '.join(self._region_name(k) for k in fitted)}) are now outdated: press Fit.")
        text = HELP.format(html.escape(" ".join(bits)))
        if failed:
            text += "".join(AMBER_NOTE.format(html.escape(f"{self._region_name(k)}: {m}")) for k, m in failed)
        self.bg_all_note.object = text
        self._refresh_record()
        self._draw()

    def _source_html(self, cal: Calibration) -> str:
        """Where the reference value comes from, under the popover's fields."""
        if cal.reference == "preset" and cal.preset_name:
            text = f"Preset “{cal.preset_name}” · {cal.preset_line} · source: {cal.preset_source}"
        elif cal.reference == "c1s":
            text = "Adventitious carbon: the C 1s maximum is moved to the value above (284.8 eV unless you change it)."
        elif cal.reference == "internal":
            text = "A peak of your sample moved to the value you type; no value is assumed."
        elif cal.reference == "manual":
            text = "A shift you type, added to every binding energy of the sample."
        else:
            text = "No calibration: binding energies as measured."
        return HELP.format(html.escape(text))

    # ------------------------------------------------------------------------------------------------------------ tests

    def select_region_label(self, label: str) -> None:
        """Show the region with this label: a line (``S 2p``) or a copy label of ``region_options`` (``C 1s · file 120 · PE 55 eV``)."""
        key = region_options(self.regions).get(label)
        if key is None:
            key = self._in_use()[label].key
        region = next(r for r in self.regions if r.key == key)
        if region.line != self.region_select.value:
            self.region_select.value = region.line
        if self.current_region != key:
            self.source_select.value = key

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


__all__ = ["AXIS_CALIBRATED", "AXIS_MEASURED", "STEPS", "XpsSection", "calibration_chip_text", "ev_text", "parse_ev", "region_options"]
