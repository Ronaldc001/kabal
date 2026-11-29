"""The "Identify peaks" block (XRD Part 4, 2026-11-19; laid out again in round 1128 xrd-ux part 1), shared by Compare (cascade and
"vs state of charge") and the XRD workspace's Phases tab.

Under the plot, in this order (:attr:`IdentifyControls.panel`):

a. **Phases** card: one row per reference phase (its symbol in its stable colour, its name, a status pill in plain words — Present /
   Possible / Not found —, the evidence "4 of 5 main peaks", its own fitted shift "shift +0.01 %" and an eye toggle that shows or
   hides its markers and sticks). The header holds the "?" with the assignment rule, the Identify peaks switch, the scan shown (Compare,
   several scans) and "+ Add phase". The numeric score is only in the row's hover.
b. One line "Peaks: 42 found · 38 explained · 4 unexplained" with "Show table ▸" (closed by default): one row per observed peak (2θ
   obs, phase, hkl, 2θ ref, Δ after the shift correction, status chip), sortable, filter chips All / Unexplained / Overlap; the
   alternatives of a peak appear when its row is opened. Pure HTML and CSS (radio inputs and ``:has()``), no round trip to the server.
c. **Settings ⚙** (closed by default): every technical setting, short labels, the explanations in "?" tooltips.

The figures draw the symbols (``xrd_render.identify_scan`` / ``identification_marks``); the settings travel in the PlotSpec as
``analysis.identify`` (:meth:`IdentifyControls.settings`).
"""

from __future__ import annotations

import html
import io
import logging
import math
from collections.abc import Callable
from typing import Any

import panel as pn

from kabal.core.xrd.identify import ASSIGNMENT_RULE, CAVEAT, Identification, match_rows, rows_to_csv
from kabal.ui.style import (
    ACCENT,
    BUTTON_BORDER,
    GRID,
    ICON_BUTTON_CSS,
    MUTED,
    STATUS_SELECT_CSS,
    TEXT,
    TOOLBAR_BUTTON_CSS,
    css_tooltip,
)

logger = logging.getLogger(__name__)

#: the "Internal standard" choice for none
NO_STANDARD = "None"

_SYMBOL_GLYPH = {
    "circle": "●", "triangle-up": "▲", "square": "■", "diamond": "◆", "star": "★", "pentagon": "⬟", "hexagon": "⬢",
    "triangle-down": "▼", "cross": "✚", "x": "✖",
}  # fmt: skip

#: the status pill of a phase (fill, text) and its word
STATUS_PILL = {
    "present": ("#e6f2ea", "#1e6b3a", "Present"),
    "possible": ("#fef3c7", "#7c4a03", "Possible"),
    "not found": ("#f1f1ef", MUTED, "Not found"),
}
#: the status chip of a peak in the table (fill, text, border)
PEAK_CHIP = {
    "assigned": ("#edf1f6", ACCENT, "#edf1f6"),
    "overlap": ("#fef3c7", "#7c4a03", "#fef3c7"),
    "unexplained": ("#f1f1ef", MUTED, "#f1f1ef"),
    "weak": ("#ffffff", MUTED, "#b8bcc4"),
}

#: Lucide "eye" / "eye-off" (24 px grid, 2 px strokes), muted grey, as data URLs for the eye toggle's box
_EYE = ("<svg xmlns='http://www.w3.org/2000/svg' width='24' height='24' viewBox='0 0 24 24' fill='none' stroke='%235b5e64' stroke-width='2' "
        "stroke-linecap='round' stroke-linejoin='round'><path d='M2 12s3-7 10-7 10 7 10 7-3 7-10 7-10-7-10-7Z'/><circle cx='12' cy='12' r='3'/></svg>")  # fmt: skip
_EYE_OFF = ("<svg xmlns='http://www.w3.org/2000/svg' width='24' height='24' viewBox='0 0 24 24' fill='none' stroke='%23a3a7ae' stroke-width='2' "
            "stroke-linecap='round' stroke-linejoin='round'><path d='M9.88 9.88a3 3 0 1 0 4.24 4.24'/><path d='M10.73 5.08A10.43 10.43 0 0 1 12 5c7 0 10 7 10 7a13.16 "
            "13.16 0 0 1-1.67 2.68'/><path d='M6.61 6.61A13.526 13.526 0 0 0 2 12s3 7 10 7a9.74 9.74 0 0 0 5.39-1.61'/><line x1='2' x2='22' y1='2' y2='22'/></svg>")  # fmt: skip
#: the eye toggle: a checkbox drawn as an eye (ticked = shown); its text (the phase's name) is kept for assistive tools, not drawn
EYE_CSS = f"""
:host {{ width: 32px !important; height: 32px !important; display: flex !important; align-items: center !important; justify-content: center !important; }}
label {{ display: flex !important; align-items: center !important; justify-content: center !important; width: 32px; height: 32px; margin: 0 !important; cursor: pointer; border-radius: 6px; }}
label:hover {{ background: #f6f5f2; }}
input[type=checkbox] {{ appearance: none; -webkit-appearance: none; width: 20px; height: 20px; margin: 0 !important; cursor: pointer; border: none;
  background: url("data:image/svg+xml;utf8,{_EYE_OFF}") center / 20px 20px no-repeat; }}
input[type=checkbox]:checked {{ background-image: url("data:image/svg+xml;utf8,{_EYE}"); }}
input[type=checkbox]:focus-visible {{ outline: 2px solid {ACCENT}; outline-offset: 2px; border-radius: 4px; }}
span, .bk-label {{ position: absolute !important; width: 1px !important; height: 1px !important; overflow: hidden !important; clip: rect(0 0 0 0) !important; white-space: nowrap !important; }}
"""
#: an outline button of size M (32 px): "+ Add phase", "Export CSV"
OUTLINE_M_CSS = f"""
:host {{ height: 32px !important; }}
.bk-btn {{ height: 32px !important; min-height: 32px !important; box-sizing: border-box !important; padding: 0 12px !important; font-size: 14px !important;
  background: #ffffff !important; color: {ACCENT} !important; border: 1px solid {BUTTON_BORDER} !important; border-radius: 6px !important; white-space: nowrap !important; }}
.bk-btn:hover {{ background: #f6f5f2 !important; }}
"""
#: a quiet text button that opens or closes something ("Show table ▸", "Settings ⚙ ▸")
DISCLOSURE_CSS = f"""
:host {{ height: 32px !important; }}
.bk-btn {{ height: 32px !important; min-height: 32px !important; background: transparent !important; border: none !important; box-shadow: none !important;
  color: {ACCENT} !important; font-size: 14px !important; font-weight: 600 !important; padding: 0 4px !important; white-space: nowrap !important; }}
.bk-btn:hover {{ text-decoration: underline !important; }}
"""
#: settings fields: one body size (14 px) for the value, the label 12 px muted
FIELD_CSS = f"""
.bk-input-group > label, label.bk-input-label {{ font-size: 12px !important; color: {MUTED} !important; font-weight: 400 !important; }}
.bk-input, select.bk-input {{ font-size: 14px !important; }}
"""
CHECK_CSS = f"""
:host {{ min-height: 32px !important; display: flex !important; align-items: center !important; }}
input[type=checkbox] {{ margin: 0 6px 0 0 !important; }}
.bk-label, span {{ font-size: 14px !important; color: {TEXT} !important; }}
"""
#: the card under the plot (the same frame as the plot card)
CARD_STYLES = {
    "background": "#ffffff", "border": "1px solid #e3e1dc", "border-radius": "12px", "padding": f"{GRID}px {2 * GRID}px",
    "box-sizing": "border-box", "gap": f"{GRID // 2}px", "flex-shrink": "0", "max-height": "none", "min-width": "0",
}  # fmt: skip
FIELD_WIDTH = 200


def _help(text: str) -> pn.pane.HTML:
    """A "?" (16 px circle, muted) whose hover carries ``text`` (for widgets that have no ``description``: checkboxes, headings)."""
    return pn.pane.HTML(
        f"<span class='kabal-help-q' title='{html.escape(text, quote=True)}' style='display:inline-flex;align-items:center;justify-content:center;"
        f"width:16px;height:16px;border-radius:50%;border:1px solid #b8bcc4;color:{MUTED};font-size:11px;font-weight:600;cursor:help;"
        "line-height:1;box-sizing:border-box;'>?</span>",
        margin=0, width=16, height=32, styles={"display": "flex", "align-items": "center"},
    )  # fmt: skip


def _check_with_help(box: pn.widgets.Checkbox, text: str) -> pn.Row:
    return pn.Row(box, _help(text), margin=0, styles={"align-items": "center", "gap": f"{GRID // 2}px"}, width=FIELD_WIDTH)


def _subhead(text: str) -> pn.pane.HTML:
    return pn.pane.HTML(
        f"<div style='font-size:12px;font-weight:600;color:{MUTED};text-transform:uppercase;letter-spacing:0.04em;'>{html.escape(text)}</div>",
        margin=(GRID, 0, 0, 0), sizing_mode="stretch_width",
    )  # fmt: skip


def _fields(*objs: Any) -> pn.FlexBox:
    return pn.FlexBox(*objs, margin=0, align_items="flex-end", sizing_mode="stretch_width",
                      styles={"column-gap": f"{2 * GRID}px", "row-gap": f"{GRID}px"})  # fmt: skip


class IdentifyControls:
    """Widgets of "Identify peaks" and the block under the plot. ``on_change`` is called when a setting changes (the host redraws);
    ``on_estimate`` returns the zero shift estimated from the known phases (or None) for the "Estimate" button; ``on_add_phase`` opens
    the host's reference library ("+ Add phase")."""

    def __init__(self, on_change: Callable[[], None], on_estimate: Callable[[], float | None] | None = None, css: str = "kabal-xrd-id",
                 results_apart: bool = False, unidentified_default: bool = False,
                 on_add_phase: Callable[[], None] | None = None) -> None:  # fmt: skip
        """``results_apart``: Compare (the internal standard and the scan selector are shown; several scans)."""
        self._on_change = on_change
        self._on_estimate = on_estimate
        self._on_add_phase = on_add_phase
        self._silent = False
        self.results_apart = results_apart
        self.css = css
        fw = {"margin": 0, "width": FIELD_WIDTH, "stylesheets": [FIELD_CSS]}
        cw = {"margin": 0, "stylesheets": [CHECK_CSS]}
        self.enabled = pn.widgets.Checkbox(name="Identify peaks", value=False, css_classes=[f"{css}-toggle"], **cw)
        self.tolerance = pn.widgets.FloatInput(
            name="Tolerance ± (°)", value=0.15, start=0.001, end=5.0, step=0.01, css_classes=[f"{css}-tol"],
            description="How far a peak may be from a reflection, ± degrees 2θ for Cu Kα1. Matched in Q (Å⁻¹), so Cu and Mo scans agree.",
            **fw,
        )  # fmt: skip
        self.zero_shift = pn.widgets.FloatInput(
            name="Zero shift (°)", value=0.0, start=-5.0, end=5.0, step=0.01, css_classes=[f"{css}-zero"],
            description="Subtracted from every observed 2θ before matching: a sample-height or instrument offset (the same for all phases).",
            **fw,
        )  # fmt: skip
        self.estimate = pn.widgets.Button(
            name="Estimate", button_type="default", margin=0, css_classes=[f"{css}-estimate"], stylesheets=[OUTLINE_M_CSS],
            description="The median offset of the known phases' matched lines (±0.3°): a hint, check it.",
        )  # fmt: skip
        self.k = pn.widgets.IntInput(
            name="Strongest lines", value=5, start=1, end=50, css_classes=[f"{css}-k"],
            description="Coverage: of this many strongest expected reflections inside the scanned range, how many are found. One or two "
                        "missing (preferred orientation) cost half.",
            **fw,
        )  # fmt: skip
        self.use_intensity = pn.widgets.Checkbox(name="Intensity agreement", value=True, css_classes=[f"{css}-intensity"], **cw)
        self.threshold = pn.widgets.FloatInput(
            name="Present at score ≥", value=0.5, start=0.0, end=1.0, step=0.05, css_classes=[f"{css}-threshold"],
            description="A phase whose score (coverage, coherent shift, intensity) reaches this is Present; below it, with a line on a peak, "
                        "it is Possible. Only present phases are given peaks.",
            **fw,
        )  # fmt: skip
        self.unidentified_default = bool(unidentified_default)
        self.show_unknown = pn.widgets.Checkbox(
            name="Mark unexplained peaks (?)", value=self.unidentified_default, css_classes=[f"{css}-unknown"], **cw
        )
        self.sensitivity = pn.widgets.FloatInput(
            name="Sensitivity (σ)", value=4.0, start=2.0, end=10.0, step=0.5, css_classes=[f"{css}-sensitivity"],
            description="A peak must stand N local noise σ above its surroundings (σ from the residual after a smooth curve, per 2° window). "
                        "Never relative to the scan's maximum: a small peak next to a huge one is found the same way.",
            **fw,
        )  # fmt: skip
        self.min_width = pn.widgets.FloatInput(
            name="Min width (°)", value=0.05, start=0.0, end=2.0, step=0.01, css_classes=[f"{css}-min-width"],
            description="A peak narrower than this (FWHM, degrees 2θ) is a spike, not a reflection.", **fw,
        )  # fmt: skip
        self.track = pn.widgets.Checkbox(name="Track across scans", value=True, css_classes=[f"{css}-track"], **cw)
        self.include_weak = pn.widgets.Checkbox(name="Count weak peaks", value=False, css_classes=[f"{css}-include-weak"], **cw)
        self.counts = pn.pane.HTML("", margin=0, sizing_mode="stretch_width", css_classes=[f"{css}-counts"])
        self.weak_style = pn.widgets.RadioButtonGroup(
            name="Weak peaks", options={"Hollow": "hollow", "Same as detected": "same", "Hide": "hide"}, value="hollow",
            button_type="default", margin=0, width=2 * FIELD_WIDTH, css_classes=[f"{css}-weak-style"],
            description="Weak peaks: reflections found in this scan only at 2σ, tracked from the scans where they were detected.",
        )  # fmt: skip
        self.weak_head = pn.pane.HTML(f"<div style='font-size:12px;color:{MUTED};'>Weak peaks</div>", margin=0, width=FIELD_WIDTH)
        self._hidden: set[str] = set()
        self._phase_toggles: dict[str, pn.widgets.Checkbox] = {}
        self._phase_rows: dict[str, pn.pane.HTML] = {}
        self._phase_labels: dict[str, str] = {}
        self._phase_styles: dict[str, tuple[str, str]] = {}
        self.phase_box = pn.Column(margin=0, sizing_mode="stretch_width", css_classes=[f"{css}-phase-toggles", "kabal-xrd-phase-rows"],
                                   styles={"gap": "0", "max-height": "none", "flex-shrink": "0"})  # fmt: skip
        self.known = pn.widgets.MultiChoice(
            name="Known present", options={}, value=[], css_classes=[f"{css}-known"],
            description="Always counted as present, and matched first when the other phases are scored (e.g. the electrolyte).", **fw,
        )  # fmt: skip
        self.shown = pn.widgets.MultiChoice(
            name="Always present", options={}, value=[], css_classes=[f"{css}-shown"],
            description="Counted as present whatever their score (they are then given peaks).", **fw,
        )  # fmt: skip
        self.standard = pn.widgets.Select(
            name="Internal standard", options={NO_STANDARD: ""}, value="", css_classes=[f"{css}-standard"],
            description="A phase present in every sample in a constant amount (e.g. the electrolyte LPSCl). It is matched first like a known "
                        "phase; the semi-quantification can divide every phase's area by its area.",
            **fw,
        )  # fmt: skip
        self.standard.visible = results_apart  # only Compare has the semi-quantification
        #: a known phase or the internal standard that is not loaded (not ticked, or gone from the library): "Load a CIF for … first"
        self.warn = pn.pane.HTML("", margin=0, sizing_mode="stretch_width", css_classes=[f"{css}-warn"])
        self._names: dict[str, str] = {}  # every reference the host knows: id -> name (to name a marked phase that is not loaded)
        # several scans (Compare): which one the card and the table describe; a small muted dropdown on its own line under the header
        self.scan = pn.widgets.Select(name="Scan", options={}, css_classes=[f"{css}-scan"], margin=0, width=FIELD_WIDTH, height=24,
                                      stylesheets=[STATUS_SELECT_CSS])  # fmt: skip
        self.scan_row = pn.Row(
            pn.pane.HTML(f"<span style='font-size:12px;color:{MUTED};line-height:24px;'>Scan</span>", margin=0, height=24), self.scan,
            _help("The scan whose phases and peaks are listed here (each scan of the plot is identified on its own)."),
            margin=0, visible=False, css_classes=["kabal-xrd-phases-scan"], styles={"align-items": "center", "gap": f"{GRID}px"},
        )  # fmt: skip
        # the peaks table (one pane: its own sort and filter work in the browser)
        self.ranked = pn.pane.HTML("", margin=0, sizing_mode="stretch_width", css_classes=[f"{css}-ranked", "kabal-xrd-peaks-table"])
        self.table = self.ranked
        # ⬇ = "Export CSV" (an icon button with its tooltip, as in the workspace's card header)
        self.download = pn.widgets.FileDownload(
            callback=self._csv, filename="identified_peaks.csv", label="⬇", button_type="default", margin=0, width=32, height=32,
            css_classes=[f"{css}-csv", "kabal-icon-btn"], disabled=True,
            stylesheets=[TOOLBAR_BUTTON_CSS, ICON_BUTTON_CSS, css_tooltip("Export CSV")],
        )  # fmt: skip
        self.download.description = "Export CSV"
        self.caveat = pn.pane.HTML(f"<div style='font-size:12px;color:{MUTED};'>{html.escape(CAVEAT)}</div>", margin=0, sizing_mode="stretch_width")
        self.estimate_msg = pn.pane.HTML("", margin=0, sizing_mode="stretch_width", css_classes=[f"{css}-estimate-msg"])

        # ---- a. the Phases card
        self.add_phase = pn.widgets.Button(
            name="+ Add phase", button_type="default", margin=0, css_classes=["kabal-xrd-add-phase"], stylesheets=[OUTLINE_M_CSS],
            description="Tick reference phases, or add a CIF or peak list to the project's library.",
        )  # fmt: skip
        self.add_phase.on_click(lambda _e: self._add_phase())
        self.add_phase.visible = on_add_phase is not None
        title = pn.pane.HTML(
            f"<span style='font-size:16px;font-weight:700;color:{ACCENT};line-height:32px;'>Phases</span>", margin=0, height=32
        )
        self.rule_help = _help(ASSIGNMENT_RULE + " " + CAVEAT)
        self.rule_help.css_classes = ["kabal-xrd-phases-help"]
        self.phases_head = pn.Row(
            title, self.rule_help, self.enabled, pn.Spacer(sizing_mode="stretch_width"), self.add_phase, margin=0,
            sizing_mode="stretch_width", css_classes=["kabal-xrd-phases-head"], styles={"align-items": "center", "gap": f"{GRID}px", "flex-wrap": "wrap"},
        )  # fmt: skip
        self.phases_empty = pn.pane.HTML(
            f"<div style='font-size:14px;color:{MUTED};line-height:32px;'>No reference phase ticked: “+ Add phase”.</div>", margin=0,
            sizing_mode="stretch_width", css_classes=["kabal-xrd-phases-empty"],
        )  # fmt: skip
        self.phases_card = pn.Column(
            self.phases_head, self.scan_row, self.phase_box, self.phases_empty, self.warn, margin=0, sizing_mode="stretch_width",
            css_classes=["kabal-xrd-phases-card", f"{css}-phases-card"], styles=dict(CARD_STYLES),
        )  # fmt: skip
        # ---- b. the peaks line and the table
        self.peaks_line = pn.pane.HTML("", margin=0, css_classes=["kabal-xrd-peaks-line"], sizing_mode="stretch_width", styles={"min-width": "0"})
        self.peaks_toggle = pn.widgets.Button(name="Show table ▸", margin=0, css_classes=["kabal-xrd-peaks-toggle"], stylesheets=[DISCLOSURE_CSS])
        self.peaks_toggle.on_click(lambda _e: self._toggle_table())
        self.peaks_head = pn.Row(
            self.peaks_line, self.peaks_toggle, self.download, margin=0, sizing_mode="stretch_width",
            styles={"align-items": "center", "gap": f"{GRID}px"}, css_classes=["kabal-xrd-peaks-head"],
        )  # fmt: skip
        self.table_box = pn.Column(self.ranked, self.caveat, margin=0, sizing_mode="stretch_width", visible=False,
                                   css_classes=["kabal-xrd-peaks-body"], styles={"gap": f"{GRID}px", "max-height": "none", "flex-shrink": "0"})  # fmt: skip
        self.peaks_card = pn.Column(
            self.peaks_head, self.table_box, margin=0, sizing_mode="stretch_width", css_classes=["kabal-xrd-peaks-card"], styles=dict(CARD_STYLES),
        )  # fmt: skip
        # ---- c. Settings ⚙
        self.settings_toggle = pn.widgets.Button(name="Settings ⚙ ▸", margin=0, css_classes=["kabal-xrd-settings-toggle"], stylesheets=[DISCLOSURE_CSS])
        self.settings_toggle.on_click(lambda _e: self._toggle_settings())
        #: the host's own extra settings (the workspace: the data used, the older candidate ranking, the reference sticks)
        self.settings_extra = pn.Column(margin=0, sizing_mode="stretch_width", styles={"gap": f"{GRID}px", "max-height": "none", "flex-shrink": "0"})
        zero_row = pn.Row(self.zero_shift, self.estimate, margin=0, styles={"align-items": "flex-end", "gap": f"{GRID}px"})
        self.settings_box = pn.Column(
            _subhead("Detection"),
            _fields(self.sensitivity, self.min_width),
            self.counts,
            _subhead("Matching"),
            _fields(self.tolerance, zero_row, self.k,
                    _check_with_help(self.use_intensity, "Compare the observed and expected relative heights of the matched lines (low "
                                                         "weight; preferred orientation changes heights).")),
            self.estimate_msg,
            _subhead("Presence"),
            _fields(self.threshold, self.known, self.shown, self.standard),
            _subhead("Weak peaks and marks"),
            _fields(
                _check_with_help(self.track, "Reflections identified in at least half of the scans are looked for in the other scans at 2σ "
                                             "(weak peaks, drawn hollow)."),
                _check_with_help(self.include_weak, "Add the weak (tracked) peaks to the semi-quantification."),
                _check_with_help(self.show_unknown, "Draw a ? on every peak no phase explains."),
            ),
            pn.Column(self.weak_head, self.weak_style, margin=0, styles={"gap": "4px"}),
            self.settings_extra,
            margin=0, sizing_mode="stretch_width", visible=False, css_classes=["kabal-xrd-settings-body"],
            styles={"gap": f"{GRID}px", "flex-shrink": "0", "max-height": "none"},
        )  # fmt: skip
        self.settings_card = pn.Column(
            self.settings_toggle, self.settings_box, margin=0, sizing_mode="stretch_width", css_classes=["kabal-xrd-settings-card"],
            styles=dict(CARD_STYLES),
        )  # fmt: skip
        #: the block under the plot: Phases, Peaks, Settings ⚙
        self.panel = pn.Column(
            self.phases_card, self.peaks_card, self.settings_card, margin=0, sizing_mode="stretch_width",
            css_classes=[css, "kabal-xrd-identify-block"], styles={"gap": f"{GRID}px", "flex-shrink": "0", "max-height": "none"},
        )  # fmt: skip
        # older names, kept for the hosts and tests: the whole block
        self.box = self.panel
        self.results_box = self.panel
        self._results: dict[str, tuple[str, Identification]] = {}
        self._styles: dict[str, tuple[str, str]] = {}
        for wd in (self.enabled, self.tolerance, self.zero_shift, self.k, self.use_intensity, self.threshold, self.known, self.shown,
                   self.standard, self.show_unknown, self.sensitivity, self.min_width, self.track, self.include_weak,
                   self.weak_style):  # fmt: skip
            wd.param.watch(self._changed, "value")
        self.scan.param.watch(lambda _e: self._render_results(), "value")
        self.estimate.on_click(lambda _e: self._estimate())
        self._sync_visibility()

    # ------------------------------------------------------------------------------------------------------------- settings

    def _changed(self, _event: Any) -> None:
        self._sync_visibility()
        if not self._silent:
            self._on_change()

    def _sync_visibility(self) -> None:
        on = bool(self.enabled.value)
        self.peaks_card.visible = on
        self.phases_empty.visible = not self._phase_toggles

    def _toggle_table(self, open: bool | None = None) -> None:
        self.table_box.visible = (not self.table_box.visible) if open is None else bool(open)
        self.peaks_toggle.name = "Hide table ▾" if self.table_box.visible else "Show table ▸"

    def _toggle_settings(self, open: bool | None = None) -> None:
        self.settings_box.visible = (not self.settings_box.visible) if open is None else bool(open)
        self.settings_toggle.name = "Settings ⚙ ▾" if self.settings_box.visible else "Settings ⚙ ▸"

    def _add_phase(self) -> None:
        if self._on_add_phase is not None:
            try:
                self._on_add_phase()
            except Exception:  # never break the card; logged
                logger.exception("Could not open the reference library")

    def _not_loaded_label(self, rid: str) -> str:
        return f"{self._names.get(rid, rid)} (not loaded)"

    def _marked_options(self, options: dict[str, str], marked: list[str]) -> dict[str, str]:
        """``options`` plus the marked values that are not among them (labelled "not loaded"): they stay marked, and warned about."""
        out = dict(options)
        for v in marked:
            if v and v not in out.values():
                out[self._not_loaded_label(v)] = v
        return out

    def set_phases(self, options: dict[str, str], names: dict[str, str] | None = None, styles: dict[str, tuple[str, str]] | None = None) -> None:
        """The checked references (label -> id): the rows of the Phases card and the choices of "Known present", "Internal standard"
        and "Always present". A phase marked known present or internal standard that is no longer checked stays marked, labelled "(not
        loaded)" (the host warns: "Load a CIF for … first"); "Always present" drops it. ``names``: every reference the host knows."""
        if names is not None:
            self._names = dict(names)
        self._silent = True
        try:
            self.known.options = self._marked_options(options, list(self.known.value))
            self.shown.options = dict(options)
            self.shown.value = [v for v in self.shown.value if v in options.values()]
            std = self.standard.value or ""
            self.standard.options = {NO_STANDARD: "", **self._marked_options(options, [std])}
        finally:
            self._silent = False
        self._build_phase_toggles(options, styles)

    def _build_phase_toggles(self, options: dict[str, str], styles: dict[str, tuple[str, str]] | None = None) -> None:
        """One row per checked reference (label -> id, in the order of the figure's styles): its symbol in its colour, its name, the
        status and evidence of the scan shown, and the eye toggle (ticked = its markers and sticks are drawn)."""
        from kabal.ui.xrd_render import phase_styles

        styles = styles or phase_styles(list(options.values()))  # the host passes each phase's stored (stable) style
        key = (list(options.items()), sorted(styles.items()))
        if key == getattr(self, "_toggle_options", None):
            return  # the same phases: keep the widgets (every redraw calls set_phases)
        self._toggle_options = key
        rows, toggles, panes = [], {}, {}
        self._phase_labels = {rid: label for label, rid in options.items()}
        self._phase_styles = {rid: styles.get(rid, ("#111827", "circle")) for rid in options.values()}
        for label, rid in options.items():
            pane = pn.pane.HTML(self._row_html(rid), margin=0, sizing_mode="stretch_width", css_classes=["kabal-xrd-phase-row-text"],
                                styles={"min-width": "0"})  # fmt: skip
            box = pn.widgets.Checkbox(name=label, value=rid not in self._hidden, margin=0, css_classes=["kabal-xrd-id-phase-toggle", "kabal-xrd-eye"],
                                      stylesheets=[EYE_CSS], width=32, height=32)  # fmt: skip
            box.param.watch(lambda e, rid=rid: self._toggle_phase(rid, bool(e.new)), "value")
            toggles[rid], panes[rid] = box, pane
            rows.append(pn.Row(pane, box, margin=0, sizing_mode="stretch_width", css_classes=["kabal-xrd-phase-row"],
                               styles={"align-items": "center", "gap": f"{GRID}px", "min-height": "32px", "border-top": "1px solid #f0efec"}))  # fmt: skip
        self._phase_toggles, self._phase_rows = toggles, panes
        self._row_widgets = dict(zip(options.values(), rows, strict=True))
        self.phase_box.objects = rows
        self._order_rows()
        self._sync_visibility()

    def _row_html(self, rid: str) -> str:
        """One phase's row: symbol, name, status pill, evidence, its own shift; the hover holds the numbers behind it."""
        color, symbol = self._phase_styles.get(rid, ("#111827", "circle"))
        name = self._phase_labels.get(rid, rid)
        ident = self._current()
        score = next((s for s in ident.phases if s.key == rid), None) if ident is not None else None
        parts = [
            f"<span style='color:{color};font-size:16px;width:16px;text-align:center;flex:0 0 16px;'>{_SYMBOL_GLYPH.get(symbol, '●')}</span>",
            (f"<span class='kabal-xrd-phase-name' style='font-size:14px;color:{TEXT};font-weight:600;overflow:hidden;text-overflow:ellipsis;"
             f"white-space:nowrap;min-width:0;flex:0 1 auto;'>{html.escape(name)}</span>"),
        ]
        tip = name
        if score is None:
            off = "Identify peaks is off" if not self.enabled.value else "not checked in this scan"
            parts.append(f"<span style='font-size:12px;color:{MUTED};white-space:nowrap;'>{off}</span>")
        else:
            fill, ink, word = STATUS_PILL[score.status]
            parts.append(
                f"<span class='kabal-xrd-phase-status' style='display:inline-flex;align-items:center;height:20px;padding:0 8px;border-radius:10px;"
                f"background:{fill};color:{ink};font-size:12px;font-weight:600;white-space:nowrap;flex:0 0 auto;'>{word}</span>"
            )
            parts.append(f"<span class='kabal-xrd-phase-evidence' style='font-size:12px;color:{MUTED};white-space:nowrap;'>{html.escape(score.evidence())}</span>")
            if score.shift is not None:
                parts.append(f"<span class='kabal-xrd-phase-shift' style='font-size:12px;color:{MUTED};white-space:nowrap;'>· shift {100 * score.shift:+.2f} %</span>")
            tip = (f"{name} — score {score.score:.2f} (coverage {score.coverage:.2f}, coherent shift {score.shift_score:.2f}"
                   + (f", intensity {score.intensity_score:.2f}" if score.intensity_score is not None else "") + ")"
                   + (" · known present" if score.known else "")
                   + (f" · its own shift Δd/d {100 * score.shift:+.3f} % from {score.shift_peaks} unambiguous peaks" if score.shift is not None else ""))  # fmt: skip
        return (f"<div class='kabal-xrd-phase-line' title='{html.escape(tip, quote=True)}' style='display:flex;align-items:center;gap:{GRID}px;"
                f"min-height:32px;min-width:0;overflow:hidden;'>{''.join(parts)}</div>")  # fmt: skip

    def _order_rows(self) -> None:
        """The rows in rank order of the scan shown (known first, then by score: present phases on top); without a result, in the order
        the phases were ticked. The widgets are only moved, never rebuilt (the eye toggles keep their state)."""
        widgets = getattr(self, "_row_widgets", {})
        ident = self._current()
        order = list(widgets)
        if ident is not None:
            rank = {s.key: i for i, s in enumerate(ident.phases)}
            order.sort(key=lambda rid: rank.get(rid, len(rank)))
        rows = [widgets[rid] for rid in order]
        if rows != list(self.phase_box.objects):
            self.phase_box.objects = rows

    def phases_text(self) -> str:
        """Every phase row's HTML, in card order (for tests)."""
        return "".join(str(row.objects[0].object) for row in self.phase_box.objects)

    def _toggle_phase(self, rid: str, drawn: bool) -> None:
        if drawn:
            self._hidden.discard(rid)
        else:
            self._hidden.add(rid)
        if not self._silent:
            self._on_change()

    def hidden(self) -> list[str]:
        """The reference ids whose markers are hidden (in the order of the toggles, then any not loaded)."""
        order = [r for r in self._phase_toggles if r in self._hidden]
        return order + sorted(r for r in self._hidden if r not in self._phase_toggles)

    def not_loaded(self, available: set[str]) -> list[tuple[str, str]]:
        """``[(id, name)]`` of the phases marked known present or internal standard that are not in ``available`` (the references that
        can be matched), in the order they are marked."""
        out: list[tuple[str, str]] = []
        for rid in [*self.known.value, *([self.standard.value] if self.standard.value else [])]:
            if rid not in available and all(rid != r for r, _n in out):
                out.append((rid, self._names.get(rid, rid)))
        return out

    def show_not_loaded(self, missing: list[tuple[str, str]]) -> list[str]:
        """Show the "Load a CIF for <phase> to explain its peaks first" warnings in the Phases card; returns them (for the notes)."""
        msgs = [missing_cif_message(name) for _rid, name in missing]
        style = "font-size:12px;color:#7c4a03;background:#fef3c7;border-radius:4px;padding:2px 8px;margin-top:4px;"
        self.warn.object = "".join(f"<div class='kabal-xrd-id-warn-msg' style='{style}'>{html.escape(m)}</div>" for m in msgs)
        return msgs

    def settings(self) -> dict[str, Any]:
        """``analysis.identify`` of the PlotSpec."""
        return {
            "enabled": bool(self.enabled.value), "tolerance_deg": float(self.tolerance.value or 0.15),
            "zero_shift_deg": float(self.zero_shift.value or 0.0), "k": int(self.k.value or 5), "use_intensity": bool(self.use_intensity.value),
            "threshold": float(self.threshold.value if self.threshold.value is not None else 0.5), "known": list(self.known.value),
            "shown": list(self.shown.value), "internal_standard": self.standard.value or None,
            "show_unidentified": bool(self.show_unknown.value), "hidden": self.hidden(),
            "sensitivity": float(self.sensitivity.value or 4.0), "min_width_deg": float(self.min_width.value if self.min_width.value is not None else 0.05),
            "track": bool(self.track.value), "include_weak": bool(self.include_weak.value), "weak_style": self.weak_style.value or "hollow",
        }  # fmt: skip

    def apply(self, d: dict[str, Any] | None) -> None:
        """Show the settings of a panel being edited (no redraw)."""
        d = d or {}
        self._silent = True
        try:
            self.enabled.value = bool(d.get("enabled"))
            self.tolerance.value = float(d.get("tolerance_deg") or 0.15)
            self.zero_shift.value = float(d.get("zero_shift_deg") or 0.0)
            self.k.value = int(d.get("k") or 5)
            self.use_intensity.value = bool(d.get("use_intensity", True))
            self.threshold.value = float(d.get("threshold", 0.5))
            # a known phase or the standard of the panel that is not loaded here stays marked ("not loaded"), and is warned about
            known = [str(v) for v in d.get("known") or []]
            base = {k: v for k, v in dict(self.known.options).items() if v in known or not k.endswith("(not loaded)")}
            self.known.options = self._marked_options(base, known)
            self.known.value = known
            self.shown.value = [v for v in d.get("shown") or [] if v in self.shown.options.values()] if isinstance(self.shown.options, dict) else []
            std = str(d.get("internal_standard") or "")
            self.standard.options = {**self._marked_options(dict(self.standard.options), [std])}
            self.standard.value = std
            unknown = d.get("show_unidentified")  # 1123d: a panel saved before: "?" as the place's default, every phase drawn
            self.show_unknown.value = self.unidentified_default if unknown is None else bool(unknown)
            self._hidden = {str(v) for v in d.get("hidden") or []}
            self.sensitivity.value = float(d.get("sensitivity") or 4.0)  # 1123g; a panel saved before: the defaults
            self.min_width.value = float(d["min_width_deg"]) if d.get("min_width_deg") is not None else 0.05
            self.track.value = bool(d.get("track", True))
            self.include_weak.value = bool(d.get("include_weak", False))
            self.weak_style.value = d.get("weak_style") if d.get("weak_style") in ("hollow", "same", "hide") else "hollow"  # 1123h
            for rid, box in self._phase_toggles.items():
                box.value = rid not in self._hidden
        finally:
            self._silent = False
        self._sync_visibility()

    def _estimate(self) -> None:
        if self._on_estimate is None:
            return
        try:
            value = self._on_estimate()
        except Exception:  # never break the controls; logged and said
            logger.exception("Could not estimate the zero shift")
            value = None
        if value is None:  # next to the button
            self.estimate_msg.object = ("<div style='font-size:12px;color:#9a3412;'>No zero shift could be estimated: mark a phase as known "
                                        "present whose lines are in the pattern.</div>")  # fmt: skip
            return
        self.estimate_msg.object = ""
        self.zero_shift.value = round(float(value), 3)  # redraws through the watcher

    # -------------------------------------------------------------------------------------------------------------- results

    def show_results(self, results: dict[str, tuple[str, Identification]], styles: dict[str, tuple[str, str]]) -> None:
        """The identifications of the scans drawn (``FigureOut.identifications``): the Phases rows, the peaks line and the table of the
        chosen scan."""
        self._results, self._styles = dict(results), dict(styles)
        self.counts.object = counts_html(results)
        opts = {name: sid for sid, (name, _i) in results.items()}
        self._silent = True
        try:
            keep = self.scan.value if self.scan.value in opts.values() else (next(iter(opts.values())) if opts else None)
            self.scan.options = opts
            self.scan.value = keep
            self.scan_row.visible = len(opts) > 1
        finally:
            self._silent = False
        self._render_results()

    def _current(self) -> Identification | None:
        if not self.enabled.value:
            return None
        sid = self.scan.value
        return self._results[sid][1] if sid in self._results else None

    def _render_results(self) -> None:
        for rid, pane in self._phase_rows.items():
            pane.object = self._row_html(rid)
        self._order_rows()
        ident = self._current()
        if ident is None:
            self.ranked.object = ""
            self.peaks_line.object = ""
            self.download.disabled = True
            return
        n_weak = len(getattr(ident, "weak", []) or [])
        weak = f" · {n_weak} weak" if n_weak else ""
        self.peaks_line.object = (
            f"<span style='font-size:14px;color:{TEXT};line-height:32px;'><b>Peaks:</b> {len(ident.peaks)} found · "
            f"{ident.explained} explained · {ident.unexplained} unexplained{weak}</span>"
        )
        self.ranked.object = peaks_table_html(ident, self._styles)
        self.download.disabled = False

    def _csv(self) -> io.StringIO:
        """Every identified scan's matches in one CSV (a ``scan`` column first)."""
        parts: list[str] = []
        for sid, (name, ident) in self._results.items():
            text = rows_to_csv(match_rows(ident), [f"scan: {name} ({sid})", f"wavelength: {ident.wavelength:.6g} Å", settings_line(ident)])
            parts.append(text)
        return io.StringIO("\n".join(parts) if parts else "# nothing identified\n")


def peak_counts(results: dict[str, tuple[str, Identification]]) -> list[tuple[str, int, int]]:
    """``[(scan name, detected peaks, weak peaks)]`` of the identified scans (round 1123g: the live count under the sensitivity)."""
    return [(name, len(ident.peaks), len(getattr(ident, "weak", []) or [])) for _sid, (name, ident) in results.items()]


def counts_html(results: dict[str, tuple[str, Identification]]) -> str:
    """"Detected peaks: scan1 12 · scan2 9 (+2 weak)" (empty when nothing is identified)."""
    rows = peak_counts(results)
    if not rows:
        return ""
    parts = [f"{html.escape(n)} {d}" + (f" (+{w} weak)" if w else "") for n, d, w in rows]
    return f"<div style='font-size:12px;color:{MUTED};'>Detected peaks: {' · '.join(parts)}</div>"


def missing_cif_message(name: str) -> str:
    """The warning for a phase marked known present / internal standard that is not loaded (2026-11-20, the user's wording)."""
    return f"Load a CIF for {name} to explain its peaks first"


def settings_line(ident: Identification) -> str:
    s = ident.settings
    return (f"tolerance ±{s.tolerance_deg:g}° 2θ (Cu Kα1, matched in Q), zero shift {s.zero_shift_deg:+g}°, k = {s.k_strongest}, "
            f"intensity term {'on' if s.use_intensity else 'off'}, threshold {s.threshold:g}; peaks go to the closest present phase "
            "after its own shift correction, overlap within a third of the tolerance")  # fmt: skip


# ----------------------------------------------------------------------------------------------------------- the peaks table

#: columns of the table: (key, header, right-aligned, tooltip)
_COLUMNS = (
    ("tt", "2θ obs", True, "Observed peak position (degrees 2θ, as measured)."),
    ("phase", "Phase", False, "The present phase the peak is assigned to; “B?” = only a possible phase (not present) is near it."),
    ("hkl", "hkl", False, "The reflection of that phase."),
    ("ref", "2θ ref", True, "Where the reflection is, after the phase's own shift and the zero shift."),
    ("delta", "Δ", True, "2θ obs − 2θ ref after the shift correction; colour: within a third of the tolerance, two thirds, beyond."),
    ("status", "Status", False, ("assigned · overlap (two present phases about equally close; left out of the semi-quantification) · "
                                 "unexplained · weak (tracked from other scans).")),
)
_STATUS_ORDER = {"assigned": 0, "overlap": 1, "weak": 2, "unexplained": 3}
_GRID_COLS = "12px 64px minmax(80px,1fr) 48px 64px 56px 96px"  # 468 px with the gaps: fits a 490 px card at 1280 px

_TABLE_CSS = f"""
<style>
.kx {{ font-size: 14px; color: {TEXT}; }}
.kx input.kx-in {{ position: absolute; opacity: 0; pointer-events: none; width: 0; height: 0; }}
.kx-chips {{ display: flex; gap: 4px; margin: 0 0 {GRID}px 0; }}
.kx-chip {{ display: inline-flex; align-items: center; height: 28px; padding: 0 12px; border: 1px solid #b8bcc4; border-radius: 14px; font-size: 12px;
  color: {MUTED}; background: #fff; cursor: pointer; user-select: none; }}
.kx-chip:hover {{ background: #f6f5f2; }}
.kx:has(#kx-fa:checked) label[for=kx-fa], .kx:has(#kx-fu:checked) label[for=kx-fu], .kx:has(#kx-fo:checked) label[for=kx-fo] {{
  background: {ACCENT}; color: #fff; border-color: {ACCENT}; font-weight: 600; }}
.kx:has(#kx-fu:checked) .kx-r:not(.st-unexplained) {{ display: none; }}
.kx:has(#kx-fo:checked) .kx-r:not(.st-overlap) {{ display: none; }}
.kx-g {{ display: grid; grid-template-columns: {_GRID_COLS}; column-gap: {GRID}px; align-items: center; min-height: 32px; padding: 0 4px; }}
.kx-hd {{ font-size: 12px; font-weight: 600; color: {MUTED}; border-bottom: 1px solid #e3e1dc; }}
.kx-hd label {{ cursor: pointer; user-select: none; white-space: nowrap; }}
.kx-hd label:hover {{ color: {ACCENT}; }}
.kx-hd .kx-d {{ display: none; }}
.kx-body {{ display: flex; flex-direction: column; }}
.kx-r {{ border-bottom: 1px solid #f0efec; order: var(--o0); }}
.kx-r > summary {{ list-style: none; cursor: pointer; }}
.kx-r > summary::-webkit-details-marker {{ display: none; }}
.kx-r > summary:hover, .kx-r > .kx-g:hover {{ background: #faf9f7; }}
.kx-chev {{ color: {MUTED}; font-size: 12px; transition: transform 0.1s; display: inline-block; }}
details[open] > summary .kx-chev {{ transform: rotate(90deg); }}
.kx-num {{ text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }}
.kx-ph {{ overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0; }}
.kx-mut {{ color: {MUTED}; }}
.kx-d-mid {{ color: #7c4a03; }}
.kx-d-far {{ color: #b42318; font-weight: 600; }}
.kx-st {{ display: inline-flex; align-items: center; height: 20px; padding: 0 8px; border-radius: 10px; font-size: 12px; font-weight: 600; border: 1px solid; }}
.kx-alt {{ font-size: 12px; color: {MUTED}; padding: 0 4px {GRID}px 28px; display: flex; flex-direction: column; gap: 2px; }}
.kx-alt b {{ font-weight: 600; color: {TEXT}; }}
"""


def _sort_css() -> str:
    """Sorting by a column: one radio per (column, direction); each row carries its rank per column as ``--o<i>``; the header shows the
    label that sorts the other way and an arrow on the active column."""
    out = []
    for i, (_key, _h, _r, _t) in enumerate(_COLUMNS):
        out.append(f".kx:has(#kx-s{i}a:checked) .kx-r {{ order: var(--o{i}); }}")
        out.append(f".kx:has(#kx-s{i}d:checked) .kx-r {{ order: calc(-1 * var(--o{i})); }}")
        out.append(f".kx:has(#kx-s{i}a:checked) .kx-c{i} .kx-a {{ display: none; }} .kx:has(#kx-s{i}a:checked) .kx-c{i} .kx-d {{ display: inline; }}")
        out.append(f".kx:has(#kx-s{i}a:checked) .kx-c{i} .kx-ind::after {{ content: ' ▲'; color: {ACCENT}; }}")
        out.append(f".kx:has(#kx-s{i}d:checked) .kx-c{i} .kx-ind::after {{ content: ' ▼'; color: {ACCENT}; }}")
    return "\n".join(out) + "\n</style>"


def _glyph(styles: dict[str, tuple[str, str]], key: str) -> str:
    color, symbol = styles.get(key, ("#111827", "circle"))
    return f"<span style='color:{color};'>{_SYMBOL_GLYPH.get(symbol, '●')}</span>"


def _delta_class(delta: float | None, tol: float) -> str:
    if delta is None or tol <= 0:
        return ""
    a = abs(delta)
    return "" if a <= tol / 3.0 else ("kx-d-mid" if a <= 2.0 * tol / 3.0 else "kx-d-far")


def _fmt(v: float | None, spec: str) -> str:
    return "" if v is None else format(v, spec).replace("-", "−")


def peak_rows(ident: Identification) -> list[dict[str, Any]]:
    """One row per observed peak (round 1128), then one per weak (tracked) peak: ``tt``, ``keys`` (the phases named in the Phase cell),
    ``possible`` (those keys are only possible phases), ``hkl``, ``ref``, ``delta`` (after the shift correction), ``status`` and
    ``alts`` (``(key, name, hkl, ref, delta, present)`` of every other candidate)."""
    rows: list[dict[str, Any]] = []
    for lab in ident.labels:
        drawn = [c for c in lab.matches if c.key in lab.phases]
        primary = drawn[0] if drawn else None
        alts = [(c.key, c.name, c.hkl, c.two_theta_ref, c.delta, c.present) for c in lab.matches if primary is None or c is not primary]
        rows.append({
            "tt": lab.two_theta, "keys": [c.key for c in drawn], "names": [c.name for c in drawn],
            "possible": lab.status == "unexplained" and bool(drawn), "hkl": primary.hkl if primary else "",
            "ref": primary.two_theta_ref if primary else None, "delta": primary.delta if primary else None, "status": lab.status, "alts": alts,
            "hover": "",
        })  # fmt: skip
    zero = ident.settings.zero_shift_deg
    for w in getattr(ident, "weak", []) or []:
        s = ident.wavelength / (2.0 * float(w.d_ref)) if w.d_ref else 2.0
        ref = 2.0 * math.degrees(math.asin(s)) + zero if 0.0 < s < 1.0 else None
        rows.append({
            "tt": float(w.two_theta), "keys": [w.key], "names": [w.name], "possible": False, "hkl": w.hkl, "ref": ref,
            "delta": (float(w.two_theta) - ref) if ref is not None else None, "status": "weak", "alts": [], "hover": w.hover(),
        })  # fmt: skip
    return rows


def peaks_table_html(ident: Identification, styles: dict[str, tuple[str, str]]) -> str:
    """The peaks table (see the module doc): filter chips, a sortable header, one row per observed peak (and per weak peak)."""
    rows = peak_rows(ident)
    tol = float(ident.settings.tolerance_deg)
    n_unexp = sum(1 for r in rows if r["status"] == "unexplained")
    n_over = sum(1 for r in rows if r["status"] == "overlap")
    ranks: dict[str, dict[int, int]] = {}
    keys = {
        "tt": lambda r: r["tt"],
        "phase": lambda r: (" / ".join(r["names"]) or "~").lower(),
        "hkl": lambda r: r["hkl"] or "~",
        "ref": lambda r: r["ref"] if r["ref"] is not None else 1e9,
        "delta": lambda r: abs(r["delta"]) if r["delta"] is not None else 1e9,
        "status": lambda r: (_STATUS_ORDER.get(r["status"], 9), r["tt"]),
    }
    for col, fn in keys.items():
        order = sorted(range(len(rows)), key=lambda i, fn=fn: (fn(rows[i]), rows[i]["tt"]))
        ranks[col] = {i: k + 1 for k, i in enumerate(order)}
    radios = "".join(
        f"<input class='kx-in' type='radio' name='kx-sort' id='kx-s{i}{d}'{' checked' if (i == 0 and d == 'a') else ''}>"
        for i in range(len(_COLUMNS)) for d in ("a", "d")
    )  # fmt: skip
    radios += ("<input class='kx-in' type='radio' name='kx-filter' id='kx-fa' checked><input class='kx-in' type='radio' name='kx-filter' id='kx-fu'>"
               "<input class='kx-in' type='radio' name='kx-filter' id='kx-fo'>")  # fmt: skip
    chips = (f"<div class='kx-chips'><label class='kx-chip' for='kx-fa'>All {len(rows)}</label>"
             f"<label class='kx-chip' for='kx-fu'>Unexplained {n_unexp}</label><label class='kx-chip' for='kx-fo'>Overlap {n_over}</label></div>")  # fmt: skip
    head = ["<div class='kx-g kx-hd'><span></span>"]
    for i, (_key, h, right, tip) in enumerate(_COLUMNS):
        cls = "kx-num" if right else ""
        head.append(
            f"<span class='kx-c{i} {cls}' title='{html.escape(tip, quote=True)}'><label class='kx-a' for='kx-s{i}a'>{h}</label>"
            f"<label class='kx-d' for='kx-s{i}d'>{h}</label><span class='kx-ind'></span></span>"
        )
    head.append("</div>")
    body = []
    for i, r in enumerate(rows):
        order = ";".join(f"--o{c}:{ranks[col][i]}" for c, col in enumerate(keys))
        if r["keys"]:
            names = " / ".join(f"{_glyph(styles, k)} {html.escape(n)}" for k, n in zip(r["keys"], r["names"], strict=True))
            phase = f"<span class='kx-mut'>{names}?</span>" if r["possible"] else names
        else:
            phase = "<span class='kx-mut'>—</span>"
        fill, ink, border = PEAK_CHIP[r["status"]]
        chip = f"<span class='kx-st' style='background:{fill};color:{ink};border-color:{border};'>{r['status']}</span>"
        mut = " kx-mut" if r["possible"] else ""
        cells = (
            f"<span class='kx-num'>{_fmt(r['tt'], '.3f')}</span><span class='kx-ph'>{phase}</span>"
            f"<span class='{mut.strip()}'>{html.escape(r['hkl'])}</span><span class='kx-num{mut}'>{_fmt(r['ref'], '.3f')}</span>"
            f"<span class='kx-num {'' if r['possible'] else _delta_class(r['delta'], tol)}{mut}'>{_fmt(r['delta'], '+.3f')}</span><span>{chip}</span>"
        )
        hover = f" title='{html.escape(r['hover'], quote=True)}'" if r["hover"] else ""
        if r["alts"]:
            alts = "".join(
                f"<div>{_glyph(styles, k)} <b>{html.escape(n)}</b>" + ("" if present else " (not present)")
                + (f" · ({html.escape(hkl)})" if hkl else "") + (f" · 2θ ref {_fmt(ref, '.3f')}" if ref is not None else "")
                + f" · Δ {_fmt(d, '+.3f')}</div>"
                for k, n, hkl, ref, d, present in r["alts"]
            )  # fmt: skip
            body.append(
                f"<details class='kx-r st-{r['status']}' style='{order}'{hover}><summary class='kx-g'><span class='kx-chev'>▸</span>{cells}"
                f"</summary><div class='kx-alt'><div>Alternatives:</div>{alts}</div></details>"
            )
        else:
            body.append(f"<div class='kx-r st-{r['status']}' style='{order}'{hover}><div class='kx-g'><span></span>{cells}</div></div>")
    empty = "" if rows else "<div class='kx-mut' style='padding:8px 4px;'>No peak found with these detection settings.</div>"
    return (f"{_TABLE_CSS}{_sort_css()}<div class='kx kabal-xrd-id-table'>{radios}{chips}{''.join(head)}"
            f"<div class='kx-body'>{''.join(body)}</div>{empty}</div>")


def ranked_html(ident: Identification, styles: dict[str, tuple[str, str]]) -> str:
    """The phases ranked (known first) with their status and evidence (an HTML list; the card draws its own rows)."""
    rows = []
    for s in ident.phases:
        fill, ink, word = STATUS_PILL[s.status]
        rows.append(f"<div class='kabal-xrd-id-phase'>{_glyph(styles, s.key)} {html.escape(s.name)} "
                    f"<span style='background:{fill};color:{ink};'>{word}</span> {html.escape(s.evidence())}</div>")  # fmt: skip
    return "<div class='kabal-xrd-id-ranked'>" + "".join(rows) + "</div>"


def table_html(ident: Identification, max_rows: int = 60) -> str:  # max_rows: kept for callers; the table is not cut
    """The peaks table without phase colours (older callers)."""
    return peaks_table_html(ident, {})


__all__ = [
    "NO_STANDARD", "IdentifyControls", "missing_cif_message", "peak_rows", "peaks_table_html", "ranked_html", "settings_line", "table_html",
]  # fmt: skip
