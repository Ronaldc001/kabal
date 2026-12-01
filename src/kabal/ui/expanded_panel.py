"""The side panel of an expanded plot: ONE implementation shared by the Experiment and the Compare views.

Everything the user sees in that panel is built here, so both views look and behave the same:

* ``ExpandedChrome``: Close / ☆, the Update panel / Cancel box of a dashboard edit, the title and the dividers, and the
  column with the panel's styles (``build``). The only place that differs by view is the optional *Compare section*
  (experiments, plot type, shape), put at the top between two dividers.
* ``CyclingControls``: Cycles, Direction, Units and the option boxes of the four cycling plots (Plot Options, dQ/dV settings,
  Peak Detection, Capacity & CE, Retention).
* ``EisOptions``: the option boxes of the EIS plots (Nyquist options, Bode options) and the area / marker widgets.

The view owns the state (plain attributes read and written by the widgets here, see ``CyclingHost``); a widget changes the
attribute and calls ``on_change(key)``, and the view reacts (render, mirror in its other controls).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any, Protocol

import panel as pn

from kabal.ui.add_to_dashboard import StarButton
from kabal.ui.axis_range_controls import AxisRangeControls
from kabal.ui.dqdv_settings import DqdvFields
from kabal.ui.legend_name_controls import LegendNameControls
from kabal.ui.one_c_controls import OneCControls
from kabal.ui.potential_window_controls import PotentialWindowControls
from kabal.ui.properties_sidebar import TOGGLE_BUTTON_GROUP_CSS
from kabal.ui.rate_controls import CurrentControls
from kabal.ui.section_card import SectionCard, section_card

#: Label of the "pick cycles" mode (the state value in both views).
PICK = "Pick..."
#: five segments in the 300 px side panel (All | First | Last | One | Pick…): tighter padding so none is cut (docs/ui_style.md)
logger = logging.getLogger(__name__)

NARROW_SEGMENTS_CSS =".bk-btn-group .bk-btn { padding-left: 4px !important; padding-right: 4px !important; font-size: 0.8rem !important; }"
#: the Experiment view's Rate capability card (Phase 12b; not a dashboard kind yet)
RATE_SUMMARY_KIND = "rate_summary"
CYCLE_MODES = ["All", "First", "Last", "One", PICK]  # Phase 12b round 2: one Cycles control (within each step for a rate series)
#: the plots of capacity type: First / Last / One do not apply to them (only Pick... narrows their cycles, 2026-11-19)
CAPACITY_KINDS = ("capacity_ce", "retention", "rate_summary")
#: First / Last / One greyed on a capacity-type plot (they still apply to the profiles and dQ/dV of the same view)
GREY_PER_CYCLE_CSS = (
    ".bk-btn-group .bk-btn:nth-child(2), .bk-btn-group .bk-btn:nth-child(3), .bk-btn-group .bk-btn:nth-child(4) "
    "{ opacity: 0.45 !important; }"
)
PER_CYCLE_TIP = "First, Last and One apply to the voltage profiles and dQ/dV only. On this plot only Pick... narrows the cycles (e.g. 2-16)."
PICK_RULE = (
    "Cycle numbers as shown, after \u201cTreat cycle N as cycle 1\u201d; in Compare each experiment uses its own numbering. "
    "Narrows every cycling plot (Capacity & CE and Retention too)."
)
DIRECTIONS = ["Charge", "Discharge", "Both"]
UNITS = ["mAh", "mAh/g", "mAh/cm²"]
#: Cycling plot kinds (the PlotSpec kinds) and the EIS ones the panel knows.
CYCLING_KINDS = ("profile", "dqdv", "capacity_ce", "retention")
#: the plots whose branches can take their cycles apart (round 1123b, ``core.analysis.branch_cycles``)
BRANCH_KINDS = ("profile", "dqdv")
EIS_KINDS = ("nyquist", "bode", "drt")

EXPANDED_SIDE_PANEL_CSS = """
:host, :host(.kabal-expanded-side-panel), .kabal-expanded-side-panel {
  flex: 0 0 300px !important;
  min-width: 280px !important;
  max-width: 320px !important;
  width: 300px !important;
  height: 100% !important;
  display: flex !important;
  flex-direction: column !important;
  border-right: 1px solid #e3e1dc !important;
  padding-right: 16px !important;
  box-sizing: border-box !important;
  overflow-y: auto !important;
  overflow-x: hidden !important;
  gap: 12px !important;
}
"""

#: Inline styles of the side panel (the same dict for every view).
SIDE_PANEL_STYLES = {
    "flex": "0 0 300px", "min-width": "280px", "max-width": "320px", "width": "300px", "height": "100%", "display": "flex",
    "flex-direction": "column", "border-right": "1px solid #e3e1dc", "padding-right": "16px", "box-sizing": "border-box",
    "overflow-y": "auto", "overflow-x": "hidden", "gap": "12px",
}  # fmt: skip
FLEX_COLUMN = {
    "gap": "10px",
    "min-width": "0",
}  # a Panel Column is already a flex column; an inline display would defeat ``visible``
_HEAD = "font-size:13px; font-weight:600; color:#1c1d1f; margin-bottom:4px;"


def heading(text: str) -> pn.pane.HTML:
    """A section header of the side panel."""
    return pn.pane.HTML(f"<div class='kabal-panel-heading' style='{_HEAD}'>{text}</div>", margin=0)


def divider() -> pn.pane.HTML:
    return pn.pane.HTML(
        "<hr style='border:none; border-top:1px solid #e3e1dc; margin:6px 0;'>", margin=0, sizing_mode="stretch_width"
    )


def title_html(text: str) -> str:
    return f"<h3 style='margin:4px 0 0 0; font-size:16px; font-weight:700; color:#1c1d1f; word-break:break-word;'>{text}</h3>"


def _range_pane(host: Any) -> Any:
    """The pane a host view shows its expanded / one plot in (``host.range_pane()``), for the axis-range controls; None without one."""
    fn = getattr(host, "range_pane", None)
    return fn() if callable(fn) else None


def set_visible(box: Any, show: bool) -> None:
    """Show or hide a box that may carry an inline ``display`` style (which would override ``visible``)."""
    box.visible = show
    if "display" in (box.styles or {}):
        box.styles = {**box.styles, "display": "flex" if show else "none"}


# --------------------------------------------------------------------------------------------------------------- chrome


#: a small (S, 28 px) outline button: the retention reference's ✓ Confirm / Use the suggestion
_SMALL_BTN = ".bk-btn { height: 28px !important; background: #ffffff !important; border: 1px solid #8a8f98 !important; }"


class ExpandedChrome:
    """Close / ☆ row, edit box (Update panel / Cancel), title and dividers of an expanded plot's side panel."""

    def __init__(
        self,
        *,
        on_close: Callable[[], None] | None,
        star: StarButton,
        get_edit_hooks: Callable[[], Any],
        title: str = "Expanded Plot",
    ) -> None:
        self.close_btn = pn.widgets.Button(
            name="✕ Close", button_type="default", sizing_mode="stretch_width", height=36,
            css_classes=["kabal-expanded-close-btn", "kabal-btn-secondary"], styles={"font-weight": "600", "width": "100%"},
            visible=on_close is not None,
        )  # fmt: skip
        if on_close is not None:
            self.close_btn.on_click(lambda _e: on_close())
        self.star = star
        export = getattr(star, "export", None)  # the ⤓ of the plot (Phase 8d F3), when the view gave its star one
        self.action_row = pn.Row(
            self.close_btn, star.widget, *([export.widget] if export is not None else []),
            sizing_mode="stretch_width", margin=0, styles={"align-items": "center", "gap": "6px"},
            css_classes=["kabal-expanded-actions"],
        )  # fmt: skip
        self.edit_text = pn.pane.HTML(
            "", margin=0, sizing_mode="stretch_width", css_classes=["kabal-expanded-edit-text"]
        )
        self.update_btn = pn.widgets.Button(
            name="Update panel",
            button_type="primary",
            sizing_mode="stretch_width",
            css_classes=["kabal-expanded-edit-update"],
        )
        self.cancel_btn = pn.widgets.Button(
            name="Cancel",
            button_type="default",
            sizing_mode="stretch_width",
            css_classes=["kabal-expanded-edit-cancel"],
        )
        self.update_btn.on_click(lambda _e: self._call_hook(get_edit_hooks(), "update"))
        self.cancel_btn.on_click(lambda _e: self._call_hook(get_edit_hooks(), "cancel"))
        self.edit_box = pn.Column(
            self.edit_text,
            pn.Row(self.update_btn, self.cancel_btn, sizing_mode="stretch_width", margin=0, styles={"gap": "8px"}),
            visible=False, sizing_mode="stretch_width", css_classes=["kabal-expanded-edit-box"],
            styles={"background": "#eff6ff", "border": "1px solid #bfdbfe", "border-radius": "8px", "padding": "10px 12px", "gap": "8px", "box-sizing": "border-box"},
            margin=0,
        )  # fmt: skip
        self.title_pane = pn.pane.HTML(title_html(title), sizing_mode="stretch_width", margin=0)

    @staticmethod
    def _call_hook(hooks: Any, name: str) -> None:
        if hooks is not None:
            getattr(hooks, name)()

    def set_title(self, text: str) -> None:
        self.title_pane.object = title_html(text)

    def show_edit_box(self, text_html: str | None) -> None:
        """The Update panel / Cancel box (``None`` hides it)."""
        self.edit_text.object = text_html or ""
        self.edit_box.visible = text_html is not None

    def build(
        self,
        *sections: Any,
        compare_section: Any | None = None,
        extra_css: list[str] | None = None,
        stylesheets: list[str] | None = None,
    ) -> pn.Column:
        """The side panel: chrome, the Compare-only section (if any) and the shared sections, in this order."""
        top: list[Any] = [self.action_row, self.edit_box, self.title_pane, divider()]
        if compare_section is not None:
            top += [compare_section, divider()]
        return pn.Column(
            *top, *sections,
            css_classes=["kabal-expanded-side-panel", *(extra_css or [])], stylesheets=stylesheets or [EXPANDED_SIDE_PANEL_CSS],
            styles=dict(SIDE_PANEL_STYLES), margin=0,
        )  # fmt: skip


# ---------------------------------------------------------------------------------------------------- cycling controls


class CyclingHost(Protocol):
    """What the cycling controls read and write on a view (plain attributes)."""

    cycle_mode: str
    current_single_cycle: int
    max_available_cycle: int
    pick_cycle_spec: str
    direction_mode: str
    capacity_mode: str  # "nominal" | "specific" | "areal"
    show_grid: bool
    show_dqdv_peaks: bool
    dqdv_peak_prominence: float
    dqdv_max_peaks: int
    show_ce: bool
    ce_autoscale: bool
    ce_range_min: float
    ce_range_max: float
    show_incomplete_cycles: bool
    show_earlier_cycles: bool
    connect_steps: bool
    current_format: str  # core.analysis.rate.CURRENT_FORMATS
    retention_ref_cycle: int
    retention_skip_partial: bool
    retention_basis: str
    delta_v_mv: float
    smoothing_window_mv: float
    savgol_order: int
    # Phase 12b, the Current section (ui/rate_controls.py)
    rate_selected_keys: list[str]
    rate_color_by: str
    rate_match_by: str

    @property
    def min_available_cycle(self) -> int: ...

    def controls_locked(self) -> bool:
        """True while the view shows a loaded state in the controls (their handlers must not report it)."""
        ...


def _capacity_mode_of(units: str) -> str:
    return "nominal" if units == "mAh" else ("specific" if units == "mAh/g" else "areal")


def units_of(capacity_mode: str) -> str:
    return "mAh" if capacity_mode == "nominal" else ("mAh/g" if capacity_mode == "specific" else "mAh/cm²")


class CyclingControls:
    """Cycles, Direction, Units and the per-plot option boxes. ``box`` is the section to put in the side panel."""

    def __init__(
        self, host: CyclingHost, on_change: Callable[[str], None], on_dqdv_edit: Callable[[float, float, int], None]
    ) -> None:
        self.host = host
        self._on_change = on_change
        self._syncing = False
        self.kind = "profile"

        # Cycles
        self.cycle_mode_btn = pn.widgets.RadioButtonGroup(
            name="Cycles", options=CYCLE_MODES, value=host.cycle_mode, button_type="default", sizing_mode="stretch_width",
            css_classes=["kabal-cycles-mode"],
            stylesheets=[TOGGLE_BUTTON_GROUP_CSS, NARROW_SEGMENTS_CSS],
        )  # fmt: skip
        self.prev_btn = pn.widgets.Button(
            name="‹", width=36, height=36, button_type="default", css_classes=["kabal-stepper-btn"]
        )
        self.next_btn = pn.widgets.Button(
            name="›", width=36, height=36, button_type="default", css_classes=["kabal-stepper-btn"]
        )
        self.cycle_label = pn.pane.HTML("", margin=(6, 0, 0, 0))
        self.stepper_box = pn.Row(
            self.prev_btn, self.cycle_label, self.next_btn, visible=(host.cycle_mode == "One"), sizing_mode="stretch_width",
            styles={"align-items": "center", "justify-content": "space-between"}, margin=0,
        )  # fmt: skip
        self.pick_input = pn.widgets.TextInput(
            placeholder="e.g. 1, 2, 5 or 2-16", value=host.pick_cycle_spec, sizing_mode="stretch_width", visible=(host.cycle_mode == PICK), margin=0,
        )  # fmt: skip
        # 2026-11-19: what the picked numbers mean (under the field), and why First / Last / One are grey on a capacity-type plot
        self.pick_rule = pn.pane.HTML(
            f"<div style='font-size:12px; color:#5b5e64; line-height:1.4;'>{PICK_RULE}</div>", margin=(2, 0, 0, 0),
            sizing_mode="stretch_width", visible=(host.cycle_mode == PICK), css_classes=["kabal-pick-rule"],
        )  # fmt: skip
        # 2026-12-01: Cycles = All draws at most 20 cycles of an experiment by default; the line says so and the box draws every cycle
        self.show_all_chk = pn.widgets.Checkbox(
            name="Show all cycles", value=bool(getattr(host, "show_all_cycles", False)), margin=(4, 0, 0, 0), visible=False,
            css_classes=["kabal-show-all-cycles"],
        )  # fmt: skip
        self.cycles_shown_note = pn.pane.HTML(
            "", margin=(2, 0, 0, 0), sizing_mode="stretch_width", visible=False, css_classes=["kabal-cycles-shown-note"]
        )
        self.per_cycle_note = pn.pane.HTML(
            f"<div style='font-size:12px; color:#5b5e64; line-height:1.4;' title='{PER_CYCLE_TIP}'>First / Last / One: profiles and dQ/dV only</div>",
            margin=(2, 0, 0, 0), sizing_mode="stretch_width", visible=False, css_classes=["kabal-per-cycle-note"],
        )  # fmt: skip
        # round 1123b: the cycles of each branch of the profile and dQ/dV plots: "Same for both" (the Cycles control above, both
        # branches) or "Separate" (a Charge and a Discharge pick, one or more cycles and ranges each, displayed cycle numbers)
        from kabal.core.analysis.branch_cycles import MODE_LABELS as BRANCH_MODE_LABELS

        self._branch_labels = dict(BRANCH_MODE_LABELS)
        self.branch_btn = pn.widgets.RadioButtonGroup(
            name="Branches", options=list(self._branch_labels.values()), value=self._branch_labels.get(getattr(host, "branch_mode", "same"), "Same for both"),
            button_type="default", sizing_mode="stretch_width", css_classes=["kabal-branch-mode"], stylesheets=[TOGGLE_BUTTON_GROUP_CSS],
            margin=(6, 0, 0, 0),
        )  # fmt: skip
        self.branch_btn.description = "Same for both: both branches of the cycles above. Separate: pick the charge and the discharge cycles apart."
        self.branch_charge_input = pn.widgets.TextInput(
            name="Charge", placeholder="e.g. 2 or 1-5", value=str(getattr(host, "branch_charge", "") or ""), sizing_mode="stretch_width",
            margin=(0, 4, 0, 0), css_classes=["kabal-branch-charge"],
        )  # fmt: skip
        self.branch_discharge_input = pn.widgets.TextInput(
            name="Discharge", placeholder="e.g. 1 or 1, 10", value=str(getattr(host, "branch_discharge", "") or ""), sizing_mode="stretch_width",
            margin=(0, 0, 0, 4), css_classes=["kabal-branch-discharge"],
        )  # fmt: skip
        self.branch_rule = pn.pane.HTML(
            "<div style='font-size:12px; color:#5b5e64; line-height:1.4;'>One or more cycles and ranges each (1, 3-5), as the cycles are "
            "numbered on the plot. Only the charge branches of the Charge cycles and the discharge branches of the Discharge cycles are "
            "drawn.</div>",
            margin=(2, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-branch-rule"],
        )  # fmt: skip
        self.branch_picks = pn.Column(
            pn.Row(self.branch_charge_input, self.branch_discharge_input, sizing_mode="stretch_width", margin=0), self.branch_rule,
            sizing_mode="stretch_width", margin=0, css_classes=["kabal-branch-picks"],
        )  # fmt: skip
        self.branch_box = pn.Column(
            self.branch_btn, self.branch_picks, sizing_mode="stretch_width", margin=0, visible=False, css_classes=["kabal-branch-box"],
        )  # fmt: skip
        self.direction_btn = pn.widgets.RadioButtonGroup(
            name="Direction", options=DIRECTIONS, value=host.direction_mode, button_type="default", sizing_mode="stretch_width",
            stylesheets=[TOGGLE_BUTTON_GROUP_CSS],
        )  # fmt: skip
        self.unit_btn = pn.widgets.RadioButtonGroup(
            name="Units", options=UNITS, value=units_of(host.capacity_mode), button_type="default", sizing_mode="stretch_width",
            stylesheets=[TOGGLE_BUTTON_GROUP_CSS],
        )  # fmt: skip

        # Plot Options
        self.grid_chk = pn.widgets.Checkbox(name="Show grid", value=host.show_grid)
        # a Capacity / Retention line is cut at every current step by default (2026-11-19); this draws it across the steps
        self.connect_chk = pn.widgets.Checkbox(
            name="Connect across steps", value=getattr(host, "connect_steps", False), margin=0, css_classes=["kabal-connect-steps"],
        )
        self.connect_chk.description = "Draw the Capacity and Retention lines in one piece across the current steps (coloured by experiment only)"
        # the potential window (2026-11-19): only what happens inside it counts; stored in the PlotSpec
        self.window = PotentialWindowControls(host, lambda: self._on_change("window"))
        # axis ranges (Phase 8d review round): kept with the plot's look, by the pane the host shows the plot in
        self.ranges = AxisRangeControls(lambda: _range_pane(host))
        # legend names (2026-11-19): one text field per curve, kept with the plot's look
        self.legend_names = LegendNameControls(lambda: _range_pane(host))

        # dQ/dV settings and Peak Detection
        self.dqdv_fields = DqdvFields(on_dqdv_edit, input_width=84, css="kabal-dqdv-expanded-fields")
        self.dqdv_fields.set_values(host.delta_v_mv, host.smoothing_window_mv, host.savgol_order)
        self.dqdv_box = section_card("dQ/dV settings", self.dqdv_fields.row, css="kabal-dqdv-expanded-settings")
        self.dqdv_box.visible = False
        self.peaks_toggle = pn.widgets.Switch(
            name="Peaks",
            value=host.show_dqdv_peaks,
            width=40,
            align="center",
            margin=0,
            css_classes=["kabal-peaks-switch"],
        )
        peaks_label = pn.pane.HTML(
            "<label style='font-size:13px; font-weight:600; color:#1c1d1f; cursor:pointer; user-select:none; margin:0;'>Peaks</label>",
            align="center", margin=0,
        )  # fmt: skip
        peaks_toggle_row = pn.Row(
            peaks_label, self.peaks_toggle, styles={"align-items": "center", "gap": "8px", "cursor": "pointer"}, align="center",
            margin=(0, 0, 8, 0), css_classes=["kabal-peaks-toggle-box"],
        )  # fmt: skip
        self.prom_slider = pn.widgets.FloatSlider(
            name="Min prominence", start=0.01, end=0.20, step=0.01, value=host.dqdv_peak_prominence, sizing_mode="stretch_width",
            visible=host.show_dqdv_peaks, margin=(0, 0, 4, 0),
        )  # fmt: skip
        self.max_peaks_slider = pn.widgets.IntSlider(
            name="Max peaks / trace", start=1, end=10, step=1, value=host.dqdv_max_peaks, sizing_mode="stretch_width",
            visible=host.show_dqdv_peaks, margin=(0, 0, 4, 0),
        )  # fmt: skip
        self.peaks_table_pane = pn.Column(sizing_mode="stretch_width")
        self.peaks_card = pn.Card(
            self.peaks_table_pane, title="Peak tracking", collapsed=False, sizing_mode="stretch_width", visible=host.show_dqdv_peaks, margin=(0, 0, 8, 0),
        )  # fmt: skip
        self.peaks_box = section_card(
            "Peak Detection", peaks_toggle_row, self.prom_slider, self.max_peaks_slider, self.peaks_card, css="kabal-peaks-section",
            summary=self._peaks_summary,
        )  # fmt: skip
        self.peaks_box.visible = False

        # Capacity & CE
        self.show_ce_chk = pn.widgets.Checkbox(name="Show CE (◆)", value=host.show_ce, margin=0)
        self.ce_autoscale_chk = pn.widgets.Checkbox(name="Autoscale CE", value=host.ce_autoscale, margin=0)
        self.ce_min_input = pn.widgets.FloatInput(
            name="CE min (%)", value=host.ce_range_min, step=5.0, sizing_mode="stretch_width", margin=0
        )
        self.ce_max_input = pn.widgets.FloatInput(
            name="CE max (%)", value=host.ce_range_max, step=5.0, sizing_mode="stretch_width", margin=0
        )
        self.incomplete_chk = pn.widgets.Checkbox(
            name="Show incomplete cycles (✕)", value=host.show_incomplete_cycles, margin=0
        )
        self.earlier_chk = pn.widgets.Checkbox(
            name="Show earlier cycles (✕)", value=host.show_earlier_cycles, margin=0, css_classes=["kabal-show-earlier"],
        )  # the cycles before "Treat cycle N as cycle 1", drawn as grey ✕ at zero and below
        self.ce_box = section_card(
            "Capacity & CE", self.show_ce_chk, self.ce_autoscale_chk, self.ce_min_input, self.ce_max_input, self.incomplete_chk,
            self.earlier_chk, css="kabal-ce-options",
        )  # fmt: skip
        self.ce_box.visible = False

        # Retention: each experiment's own reference cycle (default), or one cycle for every experiment of the plot (2026-11-17)
        self.ret_own_chk = pn.widgets.Checkbox(
            name="Each experiment's own reference cycle", value=int(host.retention_ref_cycle or 0) == 0, margin=0,
            css_classes=["kabal-ret-own"],
        )  # fmt: skip
        self.ret_ref_input = pn.widgets.IntInput(
            name="Reference cycle (every experiment)", value=max(1, int(host.retention_ref_cycle or 1)), start=1,
            sizing_mode="stretch_width", margin=0, visible=int(host.retention_ref_cycle or 0) != 0, css_classes=["kabal-ret-fixed"],
        )  # fmt: skip
        # the Experiment view only: this experiment's stored reference, ✓ Confirm of a suggestion, back to the suggestion
        self.exp_ref_note = pn.pane.HTML("", margin=(4, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-ret-exp-note"])
        self.exp_ref_input = pn.widgets.IntInput(
            name="This experiment's reference cycle", value=1, start=1, sizing_mode="stretch_width", margin=(4, 0, 0, 0),
            css_classes=["kabal-ret-exp-cycle"],
        )  # fmt: skip
        self.exp_ref_confirm = pn.widgets.Button(
            name="✓ Confirm", margin=(4, 8, 0, 0), css_classes=["kabal-ret-exp-confirm"],
            stylesheets=[_SMALL_BTN + ".bk-btn { color: #7c4a03 !important; font-weight: 600 !important; }"],
            description="Store this cycle as the experiment's reference (confirmed)",
        )  # fmt: skip
        self.exp_ref_auto = pn.widgets.Button(
            name="Use the suggestion", margin=(4, 0, 0, 0), css_classes=["kabal-ret-exp-auto"],
            stylesheets=[_SMALL_BTN + ".bk-btn { color: #1f3a5f !important; }"],
            description="Forget the stored cycle: the first full cycle is suggested again",
        )  # fmt: skip
        self.exp_ref_box = pn.Column(
            self.exp_ref_note, self.exp_ref_input, pn.Row(self.exp_ref_confirm, self.exp_ref_auto, margin=0),
            margin=0, sizing_mode="stretch_width", visible=False, css_classes=["kabal-ret-exp"],
        )  # fmt: skip
        # the project's two warning thresholds (user's request 2026-11-17: editable; defaults 50 and 110 %)
        self.ret_partial_input = pn.widgets.FloatInput(
            name="Partial cycle below (% of the median capacity)", value=50.0, start=1, end=99, step=5, sizing_mode="stretch_width",
            margin=(4, 0, 0, 0), css_classes=["kabal-ret-partial"],
            description="A first cycle with less capacity than this share of the median is treated as partial; the first full cycle is suggested.",
        )  # fmt: skip
        self.ret_high_input = pn.widgets.FloatInput(
            name="Warn when retention exceeds (%)", value=110.0, start=100, end=1000, step=5, sizing_mode="stretch_width",
            margin=(4, 0, 0, 0), css_classes=["kabal-ret-high"],
            description="Retention above this value shows the 'check the reference cycle' warning.",
        )  # fmt: skip
        # the obvious pair (2026-11-17): "Reference cycle [ Auto ▾ ]" and "☐ Skip partial first cycle"; they drive the two older widgets
        self.ref_cycle_select = pn.widgets.Select(
            name="Reference cycle", options=self._ref_options(host), value=int(host.retention_ref_cycle or 0), sizing_mode="stretch_width",
            margin=0, css_classes=["kabal-ref-cycle"],
            description="The cycle the retention is relative to (100 %). Auto: each experiment's own (a partial first cycle is skipped when 'Skip partial first cycle' is on).",
        )  # fmt: skip
        self.skip_partial_chk = pn.widgets.Checkbox(
            name="Skip partial first cycle", value=bool(getattr(host, "retention_skip_partial", True)), margin=0,
            css_classes=["kabal-skip-partial"],
        )  # fmt: skip
        self.ret_own_chk.visible = False  # replaced by the Reference cycle selector (kept: it holds the Auto state)
        self.ret_ref_input.visible = False
        self.ret_basis_select = pn.widgets.Select(
            name="Retention basis", options=["discharge", "charge"], value=host.retention_basis, sizing_mode="stretch_width", margin=0,
        )  # fmt: skip
        self.ret_incomplete_chk = pn.widgets.Checkbox(
            name="Show incomplete cycles (✕)", value=host.show_incomplete_cycles, margin=0
        )
        self.ret_earlier_chk = pn.widgets.Checkbox(
            name="Show earlier cycles (✕)", value=host.show_earlier_cycles, margin=0, css_classes=["kabal-show-earlier"],
        )
        self.ret_box = section_card(
            "Retention",
            self.ref_cycle_select,
            self.skip_partial_chk,
            self.ret_own_chk,
            self.ret_ref_input,
            self.exp_ref_box,
            self.ret_partial_input,
            self.ret_high_input,
            self.ret_basis_select,
            self.ret_incomplete_chk,
            self.ret_earlier_chk,
            css="kabal-retention-options",
        )
        self.ret_box.visible = False

        # section boxes, in order
        # collapsible cards (ui/section_card.py): Cycles is open by default, the others show a one-line summary of their values
        from kabal.ui.cycle_numbering import CycleNumbering

        self.numbering = CycleNumbering(host)
        self.cycles_section = section_card(
            "Cycles", self.cycle_mode_btn, self.per_cycle_note, self.stepper_box, self.pick_input, self.pick_rule, self.cycles_shown_note,
            self.show_all_chk, self.branch_box, self.numbering.box, css="kabal-sec-cycles", open=True, summary=self._cycles_summary,
        )  # fmt: skip
        self.direction_section = section_card("Direction", self.direction_btn, css="kabal-sec-direction")
        # Phase 12b: Current (rate steps), shown only when there are two or more steps
        self.current = CurrentControls(host, lambda: self._on_change("rate"))
        self.current_section = section_card(
            "Current", self.current.box, css="kabal-sec-current", summary=self.current.summary,
        )  # fmt: skip
        self.current_section.visible = False
        self.units_section = section_card("Units", self.unit_btn, css="kabal-sec-units")
        # how a current is written in the legends, notes and bands of every cycling plot (2026-11-19)
        self.current_format_select = pn.widgets.Select(
            name="Current label format", options=self._format_options(host), value=host.current_format, sizing_mode="stretch_width",
            margin=(4, 0, 0, 0), css_classes=["kabal-current-format"],
        )  # fmt: skip
        # "1C = [ ] mA": the experiment's manual 1C (stored with the experiment, not the plot); Compare: one row per experiment
        self.one_c = OneCControls(host, lambda: self._one_c_changed())
        self._sync_format_tooltip()
        self.options_section = section_card(
            "Plot Options",
            self.grid_chk,
            self.connect_chk,
            self.window.box,
            self.current_format_select,
            self.one_c.box,
            self.ranges.box,
            self.legend_names.box,
            css="kabal-sec-options",
            summary=lambda: ("Grid on" if self.grid_chk.value else "Grid off") + (f" · {self.ranges.summary()}" if self.ranges.ranges() else "")
            + (f" · {self.window.summary()}" if self.window.summary() else ""),
        )
        self.box = pn.Column(
            self.cycles_section, self.direction_section, self.current_section, self.units_section, self.options_section,
            self.dqdv_box, self.peaks_box, self.ce_box, self.ret_box,
            sizing_mode="stretch_width", styles=FLEX_COLUMN, margin=0, css_classes=["kabal-cycling-controls"],
        )  # fmt: skip
        self._wire()
        self.refresh_cycle_label()

    # ---- wiring

    def _locked(self) -> bool:
        return self._syncing or self.host.controls_locked()

    def _wire(self) -> None:
        h = self.host

        def on_mode(e: Any) -> None:
            if self._locked():
                return
            h.cycle_mode = e.new
            self.sync_cycle_visibility()
            self._on_change("cycle_mode")

        def on_prev(_e: Any) -> None:
            if h.current_single_cycle > h.min_available_cycle:
                h.current_single_cycle -= 1
                self.refresh_cycle_label()
                self._on_change("cycle_step")

        def on_next(_e: Any) -> None:
            if h.current_single_cycle < h.max_available_cycle:
                h.current_single_cycle += 1
                self.refresh_cycle_label()
                self._on_change("cycle_step")

        def on_pick(e: Any) -> None:
            if self._locked():
                return
            h.pick_cycle_spec = str(e.new).strip()
            self.cycles_section.refresh_summary()
            self._on_change("pick")

        def on_direction(e: Any) -> None:
            if self._locked():
                return
            h.direction_mode = e.new
            self._on_change("direction")

        def on_units(e: Any) -> None:
            if self._locked():
                return
            h.capacity_mode = _capacity_mode_of(e.new)
            self._on_change("units")

        def attr(name: str, key: str, cast: Callable[[Any], Any], fallback: Any = None) -> Callable[[Any], None]:
            def _h(e: Any) -> None:
                if self._locked():
                    return
                value = e.new
                setattr(h, name, cast(fallback if value is None and fallback is not None else value))
                if key == "peaks_toggle":
                    self.sync_peaks_visibility()
                self._on_change(key)

            return _h

        def on_incomplete(e: Any) -> None:
            if self._locked():
                return
            h.show_incomplete_cycles = bool(e.new)
            self._syncing = True
            try:
                for chk in (self.incomplete_chk, self.ret_incomplete_chk):
                    if chk.value != h.show_incomplete_cycles:
                        chk.value = h.show_incomplete_cycles
            finally:
                self._syncing = False
            self._on_change("ce")

        def on_earlier(e: Any) -> None:
            if self._locked():
                return
            h.show_earlier_cycles = bool(e.new)
            self._syncing = True
            try:
                for chk in (self.earlier_chk, self.ret_earlier_chk):
                    if chk.value != h.show_earlier_cycles:
                        chk.value = h.show_earlier_cycles
            finally:
                self._syncing = False
            self._on_change("ce")

        def on_current_format(e: Any) -> None:
            if self._locked():
                return
            h.current_format = str(e.new or "auto")
            self._on_change("rate")

        def on_branch_mode(e: Any) -> None:
            if self._locked():
                return
            mode = next((k for k, v in self._branch_labels.items() if v == e.new), "same")
            h.branch_mode = mode
            if mode == "separate" and not (getattr(h, "branch_charge", "") or getattr(h, "branch_discharge", "")):
                first = self._branch_prefill()  # start from the cycles shown now, so switching never empties the plot
                h.branch_charge = h.branch_discharge = first
                self._set_silently(self.branch_charge_input, first)
                self._set_silently(self.branch_discharge_input, first)
            self.sync_cycle_visibility()
            self._on_change("branches")

        def on_branch_pick(branch: str) -> Callable[[Any], None]:
            def _h(e: Any) -> None:
                if self._locked():
                    return
                setattr(h, f"branch_{branch}", str(e.new or "").strip())
                self.cycles_section.refresh_summary()
                self._on_change("branches")

            return _h

        self.branch_btn.param.watch(on_branch_mode, "value")
        self.branch_charge_input.param.watch(on_branch_pick("charge"), "value")
        self.branch_discharge_input.param.watch(on_branch_pick("discharge"), "value")
        self.earlier_chk.param.watch(on_earlier, "value")
        self.ret_earlier_chk.param.watch(on_earlier, "value")
        self.current_format_select.param.watch(on_current_format, "value")
        self.cycle_mode_btn.param.watch(on_mode, "value")
        self.show_all_chk.param.watch(attr("show_all_cycles", "show_all_cycles", bool), "value")
        self.prev_btn.on_click(on_prev)
        self.next_btn.on_click(on_next)
        self.pick_input.param.watch(on_pick, "value")
        self.direction_btn.param.watch(on_direction, "value")
        self.unit_btn.param.watch(on_units, "value")
        self.grid_chk.param.watch(attr("show_grid", "grid", bool), "value")
        self.connect_chk.param.watch(attr("connect_steps", "ce", bool), "value")
        self.peaks_toggle.param.watch(attr("show_dqdv_peaks", "peaks_toggle", bool), "value")
        self.prom_slider.param.watch(attr("dqdv_peak_prominence", "prominence", float, 0.05), "value")
        self.max_peaks_slider.param.watch(attr("dqdv_max_peaks", "max_peaks", int, 3), "value")
        self.show_ce_chk.param.watch(attr("show_ce", "ce", bool), "value")
        self.ce_autoscale_chk.param.watch(attr("ce_autoscale", "ce", bool), "value")
        self.ce_min_input.param.watch(attr("ce_range_min", "ce", float, 80.0), "value")
        self.ce_max_input.param.watch(attr("ce_range_max", "ce", float, 102.0), "value")
        self.incomplete_chk.param.watch(on_incomplete, "value")
        self.ret_incomplete_chk.param.watch(on_incomplete, "value")
        self.ret_ref_input.param.watch(attr("retention_ref_cycle", "retention", int, 1), "value")

        def on_own(e: Any) -> None:
            if self._locked():
                return
            self.ret_ref_input.visible = False
            h.retention_ref_cycle = 0 if e.new else max(1, int(self.ret_ref_input.value or 1))
            self._on_change("retention")

        def on_ref_select(e: Any) -> None:
            if self._locked():
                return
            n = int(e.new or 0)
            h.retention_ref_cycle = n
            self._syncing = True
            try:
                self.ret_own_chk.value = n == 0
                if n:
                    self.ret_ref_input.value = n
            finally:
                self._syncing = False
            self.skip_partial_chk.disabled = n != 0  # a fixed cycle is never skipped
            self.sync_reference(getattr(h, "retention_ref", None))
            self._on_change("retention")

        def on_skip_partial(e: Any) -> None:
            if self._locked():
                return
            h.retention_skip_partial = bool(e.new)
            self._on_change("retention")

        def on_exp_ref(confirm: bool) -> None:
            setter = getattr(h, "set_experiment_reference", None)
            if setter is not None:
                setter(int(self.exp_ref_input.value or 1) if confirm else None, confirm)

        def on_thresholds(_e: Any) -> None:
            if self._locked():
                return
            catalog = getattr(h, "catalog", None)
            if catalog is None:
                return
            from kabal.core.analysis.retention_ref import set_thresholds

            try:
                set_thresholds(catalog, float(self.ret_partial_input.value or 50.0), float(self.ret_high_input.value or 110.0))
            except ValueError as exc:
                logger.warning("Retention thresholds not stored: %s", exc)
                notify = getattr(h, "notify_warning", None)
                if notify is not None:
                    notify(str(exc))
                return
            self._on_change("retention")

        self.ret_partial_input.param.watch(on_thresholds, "value")
        self.ret_high_input.param.watch(on_thresholds, "value")
        self.ret_own_chk.param.watch(on_own, "value")
        self.ref_cycle_select.param.watch(on_ref_select, "value")
        self.skip_partial_chk.param.watch(on_skip_partial, "value")
        self.exp_ref_confirm.on_click(lambda _e: on_exp_ref(True))
        self.exp_ref_auto.on_click(lambda _e: on_exp_ref(False))
        self.ret_basis_select.param.watch(attr("retention_basis", "retention", str), "value")

    def _set_silently(self, widget: Any, value: Any) -> None:
        was, self._syncing = self._syncing, True
        try:
            if widget.value != value:
                widget.value = value
        finally:
            self._syncing = was

    def _branch_prefill(self) -> str:
        """The pick both branches start from when Separate is chosen: the cycles the Cycles control shows now."""
        h = self.host
        if h.cycle_mode == "One":
            return str(int(h.current_single_cycle))
        if h.cycle_mode == PICK and h.pick_cycle_spec:
            return str(h.pick_cycle_spec)
        if h.cycle_mode in ("First", "Last"):
            return h.cycle_mode.lower()
        return str(max(1, int(getattr(h, "min_available_cycle", 1) or 1)))

    def branches_separate(self) -> bool:
        """True when the plot shown takes its cycles from the Charge / Discharge picks (Separate, profile or dQ/dV)."""
        return self.kind in BRANCH_KINDS and getattr(self.host, "branch_mode", "same") == "separate"

    @staticmethod
    def _format_options(host: Any) -> dict[str, str]:
        """The current label formats; the current density is offered only when every plotted experiment has an electrode area."""
        from kabal.core.analysis.rate import CURRENT_FORMAT_LABELS

        check = getattr(host, "current_density_available", None)
        has_area = True if check is None else bool(check())
        return {label: key for key, label in CURRENT_FORMAT_LABELS.items() if key != "density" or has_area}

    @staticmethod
    def _one_c_gaps(host: Any) -> list[str]:
        """The reasons (``needs active mass`` ...) the C-rate formats are unavailable for what the host plots; empty when 1C is known for all."""
        from kabal.core.analysis.rate import one_c_gap

        infos = getattr(host, "one_c_infos", None)
        items = infos() if callable(infos) else []
        gaps: list[str] = []
        for name, one_c in items:
            gap = one_c_gap(one_c)
            if gap:
                gaps.append(f"{name}: {gap}" if len(items) > 1 else gap)
        return gaps

    def _sync_format_tooltip(self) -> None:
        from kabal.core.analysis.rate import C_RATE_FORMATS

        check = getattr(self.host, "current_density_available", None)
        has_area = True if check is None else bool(check())
        gaps = self._one_c_gaps(self.host)
        sel = self.current_format_select
        if gaps and sel.value in C_RATE_FORMATS:  # a disabled option cannot stay selected: back to the original label
            was, self._syncing = self._syncing, True
            try:
                sel.value = "auto"
                self.host.current_format = "auto"
            finally:
                self._syncing = was
        sel.disabled_options = [k for k in C_RATE_FORMATS if k in sel.values] if gaps else []
        self.current_format_select.description = (
            "How a current is written in the legends, the rate bands and the note under the plot."
            + ("" if has_area else " Current density (mA cm⁻²) is unavailable: set the electrode area of the experiment(s) first.")
            + (f" The C-rate formats are unavailable: {'; '.join(gaps)}." if gaps else "")
        )
        self.one_c.refresh()

    def _one_c_changed(self) -> None:
        """A 1C was typed or cleared: the C-rate formats follow it, and the plots are drawn again with the new C-rates."""
        self.sync_current_format()
        self._on_change("rate")

    def sync_current_format(self) -> None:
        """Offer the formats the experiments allow (density needs the area) and show the host's choice, without reporting it."""
        h = self.host
        opts = self._format_options(h)
        was, self._syncing = self._syncing, True
        try:
            if dict(self.current_format_select.options) != opts:
                self.current_format_select.options = opts
            from kabal.core.analysis.rate import C_RATE_FORMATS

            if h.current_format not in opts.values() or (h.current_format in C_RATE_FORMATS and self._one_c_gaps(h)):
                h.current_format = "auto"  # the density of an experiment without an area: back to the original label
            if self.current_format_select.value != h.current_format:
                self.current_format_select.value = h.current_format
        finally:
            self._syncing = was
        self._sync_format_tooltip()

    @staticmethod
    def _ref_options(host: Any) -> dict[str, int]:
        """``Auto`` plus cycles 1 … the highest cycle of the plotted experiments (at most 60 entries)."""
        top = max(1, min(int(getattr(host, "max_available_cycle", 1) or 1), 60))
        return {"Auto (each experiment)": 0, **{str(c): c for c in range(1, top + 1)}}

    def _sync_ref_select(self) -> None:
        h = self.host
        opts = self._ref_options(h)
        cur = int(h.retention_ref_cycle or 0)
        if cur and str(cur) not in opts:
            opts[str(cur)] = cur
        was, self._syncing = self._syncing, True
        try:
            if dict(self.ref_cycle_select.options) != opts:
                self.ref_cycle_select.options = opts
            if self.ref_cycle_select.value != cur:
                self.ref_cycle_select.value = cur
            self.skip_partial_chk.disabled = cur != 0
        finally:
            self._syncing = was

    def _sync_thresholds(self) -> None:
        """Show the project's retention thresholds (50 / 110 % when nothing is stored or there is no project)."""
        from kabal.core.analysis.retention_ref import get_thresholds

        partial, high = get_thresholds(getattr(self.host, "catalog", None))
        was, self._syncing = self._syncing, True
        try:
            if self.ret_partial_input.value != partial:
                self.ret_partial_input.value = partial
            if self.ret_high_input.value != high:
                self.ret_high_input.value = high
        finally:
            self._syncing = was

    def sync_reference(self, ref: Any) -> None:
        """Show the experiment's reference (Experiment view): amber note while suggested / unconfirmed, the cycle in the box."""
        has = ref is not None and getattr(self.host, "set_experiment_reference", None) is not None
        self.exp_ref_box.visible = has and int(self.host.retention_ref_cycle or 0) == 0
        if not has:
            return
        from kabal.ui.retention_reference import notes_html

        self.exp_ref_note.object = notes_html([ref])
        was, self._syncing = self._syncing, True
        try:
            if ref.cycle is not None:
                self.exp_ref_input.value = int(ref.cycle)
        finally:
            self._syncing = was
        self.exp_ref_confirm.visible = ref.amber or ref.source != "stored"
        self.exp_ref_auto.visible = ref.source == "stored"

    # ---- state -> widgets

    def _cycles_summary(self) -> str:
        h = self.host
        if self.branches_separate():
            from kabal.core.analysis.branch_cycles import summary
            from kabal.ui.branch_look import host_branches

            return summary(host_branches(h))
        scope = " in each step" if getattr(h, "cycles_within_steps", False) else ""
        if h.cycle_mode == "One":
            return f"Cycle {h.current_single_cycle} of {h.max_available_cycle}{scope}"
        if h.cycle_mode in ("First", "Last"):
            return f"{h.cycle_mode} cycle{scope}"
        if h.cycle_mode == PICK:
            return f"Cycles: {h.pick_cycle_spec}" if h.pick_cycle_spec else "Cycles: pick…"
        return "All cycles"

    def _peaks_summary(self) -> str:
        if not self.peaks_toggle.value:
            return "Peaks off"
        return f"Peaks on · min prominence {self.prom_slider.value:g} · max {self.max_peaks_slider.value}"

    def refresh_cycle_label(self) -> None:
        h = self.host
        self.cycles_section.refresh_summary()
        self.cycle_label.object = (
            f"<span style='font-family: \"IBM Plex Mono\", monospace; font-size: 13px; font-weight: 500; padding: 0 4px;'>"
            f"Cycle {h.current_single_cycle} of {h.max_available_cycle}{' in each step' if getattr(h, 'cycles_within_steps', False) else ''}</span>"
        )

    def sync_cycle_visibility(self) -> None:
        separate = self.branches_separate()  # the two picks replace the Cycles control and Direction of a profile / dQ/dV plot
        self.cycle_mode_btn.visible = not separate
        self.stepper_box.visible = self.host.cycle_mode == "One" and not separate
        self.pick_input.visible = self.host.cycle_mode == PICK and not separate
        self.pick_rule.visible = self.host.cycle_mode == PICK and not separate
        self.branch_box.visible = self.kind in BRANCH_KINDS
        self.branch_picks.visible = separate
        cycling = self.kind in CYCLING_KINDS or self.kind == RATE_SUMMARY_KIND
        self.direction_section.visible = cycling and not separate
        self.cycles_section.refresh_summary()  # the card's own watchers run before the host state is set

    def sync_branches(self) -> None:
        """Show the host's branch selection (round 1123b) without reporting it."""
        h = self.host
        self._set_silently(self.branch_btn, self._branch_labels.get(getattr(h, "branch_mode", "same"), "Same for both"))
        self._set_silently(self.branch_charge_input, str(getattr(h, "branch_charge", "") or ""))
        self._set_silently(self.branch_discharge_input, str(getattr(h, "branch_discharge", "") or ""))
        self.sync_cycle_visibility()

    def sync_peaks_visibility(self) -> None:
        on = bool(self.host.show_dqdv_peaks)
        self.prom_slider.visible = on
        self.max_peaks_slider.visible = on
        self.peaks_card.visible = on and self.peaks_card_allowed

    #: The peak tracking table lists the peaks of ONE experiment (its rows carry no experiment): a view with several hides it.
    peaks_card_allowed = True

    def set_cycle_caps(self, caps: dict[str, tuple[int, int]], show_all: bool, totals: dict[str, int] | None = None) -> None:
        """2026-12-01: "Showing 20 of 83 cycles" (``caps``: experiment → (drawn, in the selection)) and the "Show all cycles" box, shown
        while a subset is drawn or while Show all is on for a selection above the default limit (``totals``)."""
        from kabal.core.cycle_check import DEFAULT_SHOWN_CYCLES

        style = "font-size:12px; color:#5b5e64; line-height:1.4;"
        if caps:
            parts = [f"{a} of {b}" for a, b in caps.values()]
            text = f"Showing {parts[0]} cycles" if len(parts) == 1 else "Showing " + ", ".join(parts) + " cycles"
        elif show_all and totals and max(totals.values(), default=0) > DEFAULT_SHOWN_CYCLES:
            text = f"Showing all {max(totals.values())} cycles"
        else:
            text = ""
        self.cycles_shown_note.object = f"<div style='{style}'>{text}</div>" if text else ""
        self.cycles_shown_note.visible = bool(text)
        self.show_all_chk.visible = bool(text)
        if bool(self.show_all_chk.value) != bool(show_all):
            self._syncing = True
            try:
                self.show_all_chk.value = bool(show_all)
            finally:
                self._syncing = False

    def sync_from_host(self) -> None:
        """Copy the view's state into every widget without reporting it (the view is the one source of truth)."""
        h = self.host
        self._syncing = True
        try:
            for widget, value in (
                (self.cycle_mode_btn, h.cycle_mode),
                (self.show_all_chk, bool(getattr(h, "show_all_cycles", False))),
                (self.pick_input, h.pick_cycle_spec),
                (self.branch_btn, self._branch_labels.get(getattr(h, "branch_mode", "same"), "Same for both")),
                (self.branch_charge_input, str(getattr(h, "branch_charge", "") or "")),
                (self.branch_discharge_input, str(getattr(h, "branch_discharge", "") or "")),
                (self.direction_btn, h.direction_mode),
                (self.unit_btn, units_of(h.capacity_mode)),
                (self.grid_chk, h.show_grid),
                (self.peaks_toggle, h.show_dqdv_peaks),
                (self.prom_slider, h.dqdv_peak_prominence),
                (self.max_peaks_slider, h.dqdv_max_peaks),
                (self.show_ce_chk, h.show_ce),
                (self.ce_autoscale_chk, h.ce_autoscale),
                (self.ce_min_input, h.ce_range_min),
                (self.ce_max_input, h.ce_range_max),
                (self.incomplete_chk, h.show_incomplete_cycles),
                (self.ret_incomplete_chk, h.show_incomplete_cycles),
                (self.earlier_chk, h.show_earlier_cycles),
                (self.ret_earlier_chk, h.show_earlier_cycles),
                (self.connect_chk, bool(getattr(h, "connect_steps", False))),
                (self.ret_own_chk, int(h.retention_ref_cycle or 0) == 0),
                (self.skip_partial_chk, bool(getattr(h, "retention_skip_partial", True))),
                (self.ret_ref_input, max(1, int(h.retention_ref_cycle or 1))),
                (self.ret_basis_select, h.retention_basis),
            ):
                if widget.value != value:
                    widget.value = value
            self.dqdv_fields.set_values(h.delta_v_mv, h.smoothing_window_mv, h.savgol_order)
            self.current.sync_from_host()
        finally:
            self._syncing = False
        self.sync_current_format()
        self.ret_ref_input.visible = False
        self._sync_ref_select()
        self.numbering.sync()
        self.window.sync()
        self._sync_thresholds()
        self.sync_reference(getattr(h, "retention_ref", None))
        self.sync_cycle_visibility()
        self.sync_peaks_visibility()
        self.refresh_cycle_label()

    def set_kind(self, kind: str) -> None:
        """Show the boxes of the plot ``kind`` (a cycling kind, or an EIS one: only the Cycles box then)."""
        self.kind = kind
        rate_card = kind == RATE_SUMMARY_KIND
        cycling = kind in CYCLING_KINDS or rate_card
        self.direction_section.visible = cycling
        self.units_section.visible = cycling
        self.options_section.visible = cycling
        self.dqdv_box.visible = kind == "dqdv"
        self.peaks_box.visible = kind == "dqdv"
        self.ce_box.visible = kind == "capacity_ce"
        self.connect_chk.visible = kind in ("capacity_ce", "retention")
        self.ret_box.visible = kind == "retention"
        self.window.box.visible = cycling
        self.window.set_kind(kind)
        capacity = kind in CAPACITY_KINDS
        self.per_cycle_note.visible = capacity
        sheets = [TOGGLE_BUTTON_GROUP_CSS, NARROW_SEGMENTS_CSS] + ([GREY_PER_CYCLE_CSS] if capacity else [])
        if list(self.cycle_mode_btn.stylesheets) != sheets:
            self.cycle_mode_btn.stylesheets = sheets
        self.sync_current_visibility()
        self.sync_peaks_visibility()
        self.sync_cycle_visibility()  # Separate branches (profile / dQ/dV) hide the Cycles control and Direction
        self.ranges.sync()
        self.legend_names.sync()
        self.numbering.box.visible = cycling and self.numbering.box.visible
        if cycling:
            self.numbering.sync()

    def set_rate_options(self, options: list[tuple[str, ...]], basis: str | None = None) -> None:
        """The steps the Current chips offer ((label, key, tooltip)); the section shows only with two or more."""
        self.current.set_options(options, basis=basis)
        self.sync_current_visibility()
        self.sync_current_format()  # the density needs the electrode area of what is plotted

    def sync_current_visibility(self) -> None:
        cycling = self.kind in CYCLING_KINDS or self.kind == RATE_SUMMARY_KIND
        self.current_section.visible = cycling and self.current.available
        self.current.show_color(self.kind in ("profile", "dqdv"))
        self.current_section.refresh_summary()

    def headers(self) -> list[str]:
        """The headers of the boxes currently shown, in order (what a test compares between the views)."""
        out: list[str] = []
        for section in self.box.objects:
            if isinstance(section, SectionCard):
                if section.visible:
                    out.append(section.title)
            elif section.visible and section.objects:
                first = section.objects[0]
                if isinstance(first, pn.pane.HTML):
                    out.append(_strip_tags(str(first.object)))
        return out


def _strip_tags(html: str) -> str:
    import re

    return re.sub(r"<[^>]+>", "", html).strip()


# ----------------------------------------------------------------------------------------------------------- EIS options


class EisHost(Protocol):
    eis_normalize_area: bool
    eis_equal_axes: bool
    eis_exclude_negative_z_re: bool
    eis_max_z_re: float | None
    eis_freq_marker_mode: str
    eis_freq_custom_list: str
    eis_freq_label_on: str

    def controls_locked(self) -> bool: ...


class EisOptions:
    """Area, Nyquist options (equal axes, Z′ filter, max Z′, frequency markers) and the Bode note."""

    def __init__(
        self,
        host: EisHost,
        on_change: Callable[[str, str], None],
        on_save_markers: Callable[[Any], None],
        open_options: bool = True,
        range_pane: Callable[[], Any] | None = None,
    ) -> None:
        """``on_change(attr, label)``: the attribute was set on the host; ``label`` names the work for the busy overlay. ``range_pane``:
        the pane the Nyquist plot is shown in (default: the host's ``range_pane()``), for the axis ranges."""
        self.host = host
        self._on_change = on_change
        self._syncing = False
        v = host
        self.area_chk = pn.widgets.Checkbox(name="Area (Ω·cm²)", value=v.eis_normalize_area, margin=0)
        self.equal_axes_chk = pn.widgets.Checkbox(
            name="Equal axes (1:1)", value=v.eis_equal_axes, margin=0, css_classes=["kabal-eis-equal-axes-chk"]
        )
        self.exclude_neg_chk = pn.widgets.Checkbox(
            name="Exclude Z′ < 0 points", value=v.eis_exclude_negative_z_re, margin=0, css_classes=["kabal-eis-exclude-neg-chk"]
        )  # fmt: skip
        self.max_z_input = pn.widgets.TextInput(
            name="Max Z′ (Ω)", value="" if v.eis_max_z_re is None else f"{v.eis_max_z_re:.3g}", placeholder="Auto (Full Range)",
            sizing_mode="stretch_width", margin=0,
        )  # fmt: skip
        self.freq_mode_sel = pn.widgets.Select(
            name="Markers", options=["None", "Every decade", "Semicircle tops", "Custom"], value=v.eis_freq_marker_mode,
            sizing_mode="stretch_width", margin=0,
        )  # fmt: skip
        self.custom_freq_input = pn.widgets.TextInput(
            name="Custom frequencies", placeholder="e.g. 1 MHz, 1 kHz, 1 Hz, 0.1 Hz", value=v.eis_freq_custom_list,
            sizing_mode="stretch_width", visible=(v.eis_freq_marker_mode == "Custom"), margin=0,
        )  # fmt: skip
        self.freq_label_on_sel = pn.widgets.Select(
            name="Label on", options=["First spectrum only", "All shown spectra"], value=v.eis_freq_label_on, sizing_mode="stretch_width", margin=0,
        )  # fmt: skip
        self.save_markers_btn = pn.widgets.Button(
            name="Save defaults",
            button_type="default",
            sizing_mode="stretch_width",
            css_classes=["kabal-btn-secondary"],
            margin=0,
        )
        self.save_markers_btn.on_click(on_save_markers)

        self.area_chk.param.watch(
            lambda e: self._set("eis_normalize_area", bool(e.new), "Updating area normalization…"), "value"
        )
        self.equal_axes_chk.param.watch(
            lambda e: self._set("eis_equal_axes", bool(e.new), "Updating axis scaling…"), "value"
        )
        self.exclude_neg_chk.param.watch(
            lambda e: self._set("eis_exclude_negative_z_re", bool(e.new), "Updating range filtering…"), "value"
        )
        self.max_z_input.param.watch(self._on_max_z, "value")
        self.freq_mode_sel.param.watch(
            lambda e: self._set("eis_freq_marker_mode", e.new, "Updating frequency markers…"), "value"
        )
        self.custom_freq_input.param.watch(
            lambda e: self._set("eis_freq_custom_list", e.new.strip(), "Updating frequency markers…"), "value"
        )
        self.freq_label_on_sel.param.watch(
            lambda e: self._set("eis_freq_label_on", e.new, "Updating frequency markers…"), "value"
        )

        self.ranges = AxisRangeControls(range_pane or (lambda: _range_pane(host)))  # Phase 8d review round (equal axes stay 1:1)
        self.nyquist_box = section_card(
            "Nyquist options", self.equal_axes_chk, self.exclude_neg_chk, self.max_z_input,
            self.freq_mode_sel, self.custom_freq_input, self.freq_label_on_sel, self.save_markers_btn, self.ranges.box,
            css="kabal-eis-ws-nyquist", open=open_options,
        )  # fmt: skip
        self.bode_box = section_card(
            "Bode options", pn.pane.HTML("<div style='font-size:12px; color:#5b5e64;'>No extra options for the Bode plot.</div>", margin=0),
            css="kabal-eis-ws-bode", open=open_options,
        )  # fmt: skip
        self.sync_visibility()

    def _set(self, attr: str, value: Any, label: str) -> None:
        if self._syncing or self.host.controls_locked():
            return
        setattr(self.host, attr, value)
        if attr == "eis_freq_marker_mode":
            self.sync_visibility()
        self._on_change(attr, label)

    def _on_max_z(self, event: Any) -> None:
        if self._syncing or self.host.controls_locked():
            return
        raw = (event.new or "").strip()
        try:
            val = float(raw) if raw else None
            self.host.eis_max_z_re = val if (val is not None and val > 0) else None
        except ValueError:
            self.host.eis_max_z_re = None
        self._on_change("eis_max_z_re", "Updating Zoom…")

    def sync_visibility(self) -> None:
        mode = self.host.eis_freq_marker_mode
        self.custom_freq_input.visible = mode == "Custom"
        self.freq_label_on_sel.visible = mode != "None"

    def sync_from_host(self) -> None:
        v = self.host
        self._syncing = True
        try:
            for widget, value in (
                (self.area_chk, v.eis_normalize_area),
                (self.equal_axes_chk, v.eis_equal_axes),
                (self.exclude_neg_chk, v.eis_exclude_negative_z_re),
                (self.max_z_input, "" if v.eis_max_z_re is None else f"{v.eis_max_z_re:.3g}"),
                (self.freq_mode_sel, v.eis_freq_marker_mode),
                (self.custom_freq_input, v.eis_freq_custom_list),
                (self.freq_label_on_sel, v.eis_freq_label_on),
            ):
                if widget.value != value:
                    widget.value = value
        finally:
            self._syncing = False
        self.sync_visibility()


class SpectraFilterControls:
    """The ``Spectra`` filter section (All / Before cycling / After discharge / After charge / Potential window).

    The same widgets in the EIS workspace and in Compare. ``get_filter`` / ``on_change`` read and write the view's
    ``SpectrumFilter``; ``count`` returns how many spectra the filter keeps (None = unknown) for the ``N spectra match`` line.
    """

    def __init__(
        self,
        get_filter: Callable[[], Any],
        on_change: Callable[[Any], None],
        count: Callable[[Any], int | None],
        is_locked: Callable[[], bool],
    ) -> None:
        from kabal.core.analysis.eis_select import FILTERS

        self._get, self._on_change, self._count, self._locked = get_filter, on_change, count, is_locked
        self._syncing = False
        flt = get_filter()
        self.filter_sel = pn.widgets.Select(
            name="Filter", options=list(FILTERS), value=flt.mode, sizing_mode="stretch_width", margin=0, css_classes=["kabal-eis-filter"],
        )  # fmt: skip
        self.window_target = pn.widgets.TextInput(
            name="E_dc target (V)", value="" if flt.target_V is None else f"{flt.target_V:g}", placeholder="e.g. 3.45",
            sizing_mode="stretch_width", margin=0, css_classes=["kabal-eis-window-target"],
        )  # fmt: skip
        self.window_tol = pn.widgets.TextInput(
            name="Tolerance (± V)", value=f"{flt.tol_V:g}", sizing_mode="stretch_width", margin=0, css_classes=["kabal-eis-window-tol"],
        )  # fmt: skip
        self.match_label = pn.pane.HTML(
            "", margin=0, css_classes=["kabal-eis-filter-match"], styles={"font-size": "12px", "color": "#5b5e64"}
        )
        for w in (self.filter_sel, self.window_target, self.window_tol):
            w.param.watch(lambda _e: self._changed(), "value")
        self.box = section_card(
            "Spectra",
            self.filter_sel,
            self.window_target,
            self.window_tol,
            self.match_label,
            css="kabal-eis-filter-box",
        )
        self.sync_from_host()

    def read(self) -> Any:
        """The filter described by the widgets (an unreadable number keeps the previous value)."""
        from kabal.core.analysis.eis_select import SpectrumFilter

        old = self._get()

        def _num(text: str, fallback: float | None) -> float | None:
            text = (text or "").strip().replace(",", ".")
            if not text:
                return None
            try:
                return float(text)
            except ValueError:
                return fallback

        tol = _num(self.window_tol.value, old.tol_V)
        return SpectrumFilter(
            self.filter_sel.value, _num(self.window_target.value, old.target_V), abs(tol) if tol else old.tol_V
        )

    def _changed(self) -> None:
        if self._locked() or self._syncing:
            return
        self._on_change(self.read())

    def sync_from_host(self) -> None:
        """Show the view's filter in the widgets and refresh the ``N spectra match`` line."""
        from kabal.core.analysis.eis_select import match_text

        f = self._get()
        self._syncing = True
        try:
            self.filter_sel.value = f.mode
            self.window_target.value = "" if f.target_V is None else f"{f.target_V:g}"
            self.window_tol.value = f"{f.tol_V:g}"
        finally:
            self._syncing = False
        window = f.mode == "Potential window"
        self.window_target.visible = self.window_tol.visible = window
        n = None if f.mode == "All" else self._count(f)
        if n is None:
            text = ""
        elif window and f.target_V is None:
            text = "Enter the target E_dc (V)"
        else:
            text = match_text(n)
        self.match_label.object = text
        self.match_label.visible = bool(text)
