"""Step ③ Fit of the XPS card (Phase 14c; design section 7, ``docs/ui_style.md`` "The XPS card").

For a non-expert: **Detect peaks** places and fits components on the background-subtracted data; **+ Add component** adds one where
the current components leave the most unexplained; **Fit** refits after a change. The components table is edited in place
(double-click); the selected component's details hold the rarer choices (shape, fixed values, links, doublet). Every control has one
help sentence. The doublet table (splitting, area ratio, FWHM rule per line) is a project setting edited in a small popover.

Energies are shown on the axis the card shows (calibrated or as measured) and stored as measured, like the background range.
"""

from __future__ import annotations

import html
import logging
import math
from dataclasses import replace
from typing import TYPE_CHECKING, Any

import pandas as pd
import panel as pn

from kabal.core.xps.doublets import FWHM_POLICIES, DoubletDefault
from kabal.core.xps.fit import (
    DEFAULT_SHAPE,
    FitLimits,
    FitModel,
    close_components,
    component_curve,
    component_label,
    component_line,
    describe_links,
    envelope,
    fwhm_bounds,
    no_doublet_message,
    shared_fwhm_anchor,
    suggest_components,
    validate_model,
)
from kabal.core.xps.identify import NIST_XPS_LABEL, NIST_XPS_URL
from kabal.core.xps.line_match import line_base
from kabal.core.xps.lineshapes import LA_EXP_BOUNDS, LA_M_BOUNDS, SHAPE_LABELS
from kabal.core.xps.state_seed import SEED_WINDOW_EV, SEED_WINDOW_MAX_EV
from kabal.core.xps.states import StateName, strip_latex, unique_names
from kabal.core.xps.warning_summary import dedupe, is_note, summarize
from kabal.storage.xps import SEED_SEP, XpsStoreError
from kabal.ui.style import SEGMENTED_CSS
from kabal.ui.xps_diagnose import DiagnosePanel
from kabal.ui.xps_fit_templates import FitTemplateBox
from kabal.ui.xps_fit_widgets import (
    CARD,
    DANGER_CSS,
    GROUP_LABEL,
    ICON_BUTTON_CSS,
    MENU_CSS,
    OUTLINE_CSS,
    PRIMARY_CSS,
    QUIET_CSS,
    TRASH_CELL,
    TRASH_SVG,
    LinesEditor,
    StatePicker,
    UndoToast,
    fit_verdict,
    verdict_header,
)
from kabal.ui.xps_plots import build_fit_figure
from kabal.ui.xrd_plots import message_figure

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from kabal.ui.xps_section import XpsSection

HELP = "<div style='font-size:12px; line-height:1.35; color:#5b5e64; margin:0;'>{}</div>"
STEP_FIT = "③ Fit"
OWN = "— own value —"
NO_STATE = "— none —"

#: one help sentence per control (user's request of 2026-11-16: usable by a non-expert)
CONTROL_HELP = {
    "detect": "Detect peaks: finds the peaks of the background-subtracted data, puts one component on each (a doublet for 2p lines) "
    "and fits them; a component is added only when it lowers the BIC. Start here.",
    "add": "+ Add: adds one component where the current ones leave the most signal unexplained.",
    "seed": "Seed from chemical states: one component (a doublet for 2p lines) per entry of this line in your chemical-state library "
    "that has an energy, centred there (calibrated axis) and kept within ± the window, named, the FWHM taken from the data's main "
    "peak; then fitted. Components that end up not significant are flagged, not removed.",
    "seed_choose": "Only the ticked states are seeded. The library is matched to this line ignoring case, spaces and a spin-orbit "
    "suffix (P 2p3/2, P2p 3/2 and p 2p all match P 2p); a 1/2 entry with the same name is the doublet's partner, not a component.",
    "weak": "Weak signal: Detect peaks also takes peaks down to 3 noise σ (instead of 5) and smooths more; for weak regions.",
    "place": "Place peak: then click on the data points where a peak is; a component (a doublet for 2p lines) is put there and "
    "fitted.",
    "fit": "Fit: adjusts every free value to the data (least squares). Run it after each change.",
    "clear": "⋯ ▸ Remove all components: deletes every component of this region (asks first). The trash icon of a row removes one "
    "component; Undo brings it back for 5 s.",
    "doublets": "Doublet table…: the spin–orbit splitting, area ratio and width rule of each line, for this project.",
    "states": "Chemical states…: the names you give components (e.g. Li2S, Ti–O), for this project; quantification and Compare "
    "follow a species across samples by its name.",
    "state": "Chemical state: the name of the species this component stands for, from your list (no energy is attached to a name).",
    "state_list": "One name per row, typed as you want it shown. Add the line, a reference binding energy and its source to get "
    "the name suggested for fitted components within 0.5 eV (calibrated axis). A name given to components cannot be removed "
    "until they get another one.",
    "suggest": "Suggested from your chemical-state library: entries of this line within 0.5 eV of the centre (calibrated axis).",
    "table": "Double-click a name, chemical state (State), centre, FWHM or % Lorentzian (% Lor.) to edit it; click a row for its details. Centre = binding energy (the "
    "2p3/2 of a doublet); Area = fitted area of the component (both partners) ± 1σ.",
    "shape": "Shape: GL is the usual XPS line (CasaXPS product form); pseudo-Voigt is the sum form. % Lorentzian sets how wide the "
    "tails are (30 = GL(30)).",
    "fixed": "Centre locked, FWHM locked, area fixed and fix % Lorentzian keep that value during the fit; a link keeps it tied to "
    "another component.",
    "la": "LA (asymmetric, for metals and graphitic carbon): a Lorentzian whose high-binding-energy side is raised to the power α and "
    "its low side to β (α < β: a tail towards high BE; α = β = 1: a plain Lorentzian of width FWHM), convolved with a Gaussian of FWHM "
    "m (eV). α and β must exceed 0.5. The area is integrated over the centre ± 20 × FWHM. Tick Fix to keep a value during the fit.",
    "center_link": "Free: fitted (within ± the window when seeded). Locked: kept at its value. Linked: kept at a fixed offset from "
    "another component (a known chemical shift).",
    "center_range": "Range: the lowest and highest centre a free peak may take (calibrated axis), or ± a half-width around the library "
    "energy: the same as \"± eV\" in the table. Empty = anywhere in the fit range.",
    "fwhm_link": "Min / Max: this component's own FWHM bounds (empty = the project's limits). Equals: the same width as another "
    "component.",
    "area_link": "Follows: keeps a fixed ratio to another component's area.",
    "doublet": "Doublet: draws both spin–orbit partners; the 2p1/2 sits at + splitting with the area ratio of the doublet table. "
    "Ti 2p and V 2p let the 2p1/2 be broader, up to the largest FWHM ratio.",
    "remove": "Trash icon: removes this component (Undo for 5 s).",
    "split_from": "Splitting from another fit: fixes the splitting at the value fitted for the same line elsewhere (e.g. a stronger "
    "sample); the source is recorded. Back to the doublet table undoes it.",
    "models": "Models tried by Detect peaks: a component is added only where a peak stands out of the noise and lowers the BIC "
    "(ΔBIC < 0). Pick another of these models to use it. The grey lines below are information only: their extra component sits "
    "where no peak stands out; to add one there, use Place peak.",
    "limits": "FWHM limits: a free width stays between these values in every fit of this project (below the instrument resolution "
    "a width is unphysical).",
    "doublet_table": "One row per line. Fixed splitting: leave Min and Max empty. FWHM 'separate' lets the high-BE partner be broader, "
    "up to the largest ratio. Saved for this project; fits already made keep their own values.",
}

#: short headers so the nine columns fit the card at 1280 px; the header tooltips give the full meaning
#: round 1122c: the per-component constraints are columns of the same table (centre window, FWHM bounds, lock and link); the table
#: scrolls sideways when the card is narrow
#: round 1122c follow-up: the centre (free | locked | → another component + ΔBE) and the area (own | → another component × k) links
#: round 1122d: the nine columns of before are the default (collapsed) view; "Constraints ▸" adds the constraint columns after them
#: round 1122f: "Line" (the component's core line) after State, shown when the region holds more than one line; "Peak type" (singlet /
#: doublet override) among the constraints
COMPACT_COLUMNS = ["Name", "State", "Line", "Centre (eV)", "FWHM (eV)", "% Lor.", "Area", "± 1σ", "Doublet", "Status"]
CONSTRAINT_COLUMNS = [
    "Centre link", "ΔBE (eV)", "± eV", "FWHM min", "FWHM max", "FWHM lock", "FWHM link", "Area link", "Area k", "Peak type",
]  # fmt: skip
#: the "Peak type" choices: as the component's line says (s: singlet; p/d/f: the doublet table), or the user's override
KIND_AUTO = "as its line"
KIND_CHOICES = {KIND_AUTO: None, "singlet": "singlet", "doublet": "doublet"}
TABLE_COLUMNS = [*COMPACT_COLUMNS, *CONSTRAINT_COLUMNS]
CONSTRAINTS_CLOSED = "Constraints ▸"
CONSTRAINTS_OPEN = "Constraints ▾"
#: round 1122d: Status and Doublet wrap inside their cell (no sideways scroll, nothing cut off); the numeric columns get fixed widths
TABLE_CSS = """
.tabulator-cell[tabulator-field="Status"], .tabulator-cell[tabulator-field="Doublet"] { white-space: normal !important; }
.tabulator-col .tabulator-col-title { white-space: normal !important; }
"""
TABLE_WIDTHS = {"Name": 96, "State": 96, "Line": 64, "Centre (eV)": 92, "FWHM (eV)": 88, "% Lor.": 64, "Area": 72, "± 1σ": 60}
AMBER_SPAN = "<span class='{cls}' style='color:#b45309; font-weight:600;'>{text}</span>"
EDITABLE = {
    "Name": "name", "State": "state", "Centre (eV)": "center", "FWHM (eV)": "fwhm", "% Lor.": "mix", "± eV": "window",
    "FWHM min": "fwhm_min", "FWHM max": "fwhm_max", "FWHM lock": "fix_fwhm", "FWHM link": "fwhm_link",
    "Centre link": "center_link", "ΔBE (eV)": "center_offset", "Area link": "area_link", "Area k": "area_ratio",
    "Line": "line", "Peak type": "peak_kind",
}  # fmt: skip
#: round 1122g: the trash column of the components table, the ⋯ menu entry, the centre modes of the details grid
TRASH_COLUMN = "remove"
MENU_CLEAR = "Remove all components…"
HIDE_LABEL_CSS = ".bk-input-group > label { display: none !important; }"
LINK_OWN = "own"
LINK_SHARED = "shared (region)"
CENTER_FREE = "free"
CENTER_LOCKED = "locked"
CENTER_LINKED = "linked"
CENTER_MODES = (CENTER_FREE, CENTER_LOCKED, CENTER_LINKED)
LINK_ARROW = "→ "
STATE_COLUMNS = ["Name", "Line", "Group", "BE (eV)", "Source", "Note"]
#: Panel's marker for a JavaScript value inside a Tabulator ``configuration`` (``panel/models/util.ts``, ``MARK``)
PANEL_JS_MARK = "--x_x--0_0--"
#: the group header of the chemical-state editor (round 1124 night): the line, then " · group" only when the group is filled, and the
#: row count; Panel's own header would read "Line: O 1s, Group: " for an entry without a group
STATE_GROUP_HEADER_JS = PANEL_JS_MARK + (
    "function(value, count, data) {"
    " var r = (data && data.length) ? data[0] : {};"
    " var esc = function(s) { return String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;'); };"
    " var line = esc(r['Line']).trim() || 'no line'; var grp = esc(r['Group']).trim();"
    " return (grp ? line + ' · ' + grp : line) + \"<span style='color:#94a3b8; margin-left:8px;'>(\" + count + \")</span>\"; }"
) + PANEL_JS_MARK
DOUBLET_COLUMNS = ["Line", "Splitting", "Min (eV)", "Max (eV)", "Area ratio", "FWHM", "Max ×", "Source"]



def _help(key: str) -> pn.pane.HTML:
    return pn.pane.HTML(
        HELP.format(html.escape(CONTROL_HELP[key])), margin=(2, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-help"]
    )

def collect_help(root: Any) -> list[Any]:
    """Every pane with the ``kabal-help`` class under ``root`` (the longer explanations shown behind ⓘ)."""
    out: list[Any] = []
    stack = [root]
    while stack:
        o = stack.pop()
        if "kabal-help" in (getattr(o, "css_classes", None) or []):
            out.append(o)
        objs = getattr(o, "objects", None)
        if isinstance(objs, list):
            stack.extend(objs)
    return out



def _fmt(v: float | None, digits: int = 2) -> str:
    return "—" if v is None or not math.isfinite(v) else f"{v:.{digits}f}"


def _num(v: Any) -> float | None:
    try:
        f = float(str(v).strip().replace("−", "-").replace(",", "."))
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _signed(v: float) -> str:
    """``+1.30`` / ``−1.80`` (a true minus sign)."""
    return f"{v:+.2f}".replace("-", "−")


def _limit_words(hits: list[str]) -> list[str]:
    """``["centre min", "FWHM max", "area 0"]`` → ``["centre at limit", "FWHM at limit", "area 0"]`` (one word per quantity)."""
    out: list[str] = []
    for h in hits:
        w = "area 0" if h == "area 0" else f"{h.split()[0]} at limit"
        if w not in out:
            out.append(w)
    return out


def status_parts(
    model: FitModel, c: Any, hits: list[str], not_significant: bool, region_line: str = "",
) -> tuple[list[str], list[str]]:  # fmt: skip
    """The Status line of one component (round 1122d): ``(constraints, flags)``, e.g. ``(["→ PS4 3- −1.80 eV", "FWHM locked"], [])``,
    ``(["area = 0.25 × PS4 3-"], [])``, ``(["free"], ["FWHM at limit ⚠"])``, ``([], ["not significant"])``. Flags are shown amber.
    Round 1122f: a component on another line than the region's starts with that line (``["V 2p", "free"]``)."""
    parts: list[str] = []
    ref = model.by_id(c.center_ref) if c.center_ref else None
    if ref is not None:
        parts.append(f"→ {component_label(ref)} {_signed(c.center_offset)} eV")
    elif c.fix_center:
        parts.append("centre locked")
    if shared_fwhm_anchor(model) is not None:
        parts.append("FWHM shared")
    elif c.fwhm_ref and model.by_id(c.fwhm_ref) is not None:
        parts.append(f"FWHM = {component_label(model.by_id(c.fwhm_ref))}")
    elif c.fix_fwhm:
        parts.append("FWHM locked")
    ref = model.by_id(c.area_ref) if c.area_ref else None
    if ref is not None:
        parts.append(f"area = {c.area_ratio:.3g} × {component_label(ref)}")
    elif c.fix_area:
        parts.append("area fixed")
    flags = [f"{w} ⚠" for w in _limit_words(hits)]
    if not_significant:
        flags.append("not significant")
    if not parts and not not_significant:
        parts.append("free")
    if region_line and c.line and line_base(c.line) != line_base(region_line):
        parts.insert(0, line_base(c.line))
    return parts, flags


def names_by_line(library: list[StateName], lines: list[str]) -> list[str]:
    """The library's state names for the State choices (round 1122f): those of the region's lines first, grouped by line in the
    order of "Lines in this region", then the rest of the library (each name once)."""
    out: list[str] = []
    for ln in lines:
        for r in library:
            if line_base(r.line) == line_base(ln) and r.name not in out:
                out.append(r.name)
    out.extend(n for n in unique_names(library) if n not in out)
    return out


def line_detail(c: Any, region_line: str) -> str:
    """The hover's first entry (round 1122f): the component's line and what it makes of the peak, e.g. "Line: V 2p · doublet Δ 7.41 eV,
    2:1, the 2p1/2 may be broader (×1.50, up to ×2)" or "Line: O 1s · singlet"."""
    ln = component_line(c, region_line)
    why = {"singlet": " (set by hand)", "doublet": " (set by hand)"}.get(c.peak_kind or "", "")
    if not c.doublet:
        return f"Line: {ln} · singlet{why}"
    ratio = f", {1 / c.ratio:.0f}:1" if c.ratio > 0 else ""
    broad = (f", the partner may be broader (×{c.fwhm_ratio:.2f}, up to ×{c.fwhm_ratio_max:g})" if c.fwhm_ratio_max > 1 else
             ", partners share one FWHM")  # fmt: skip
    return f"Line: {ln} · doublet Δ {c.splitting:.2f} eV{ratio}{broad}{why}"


def status_details(model: FitModel, c: Any, shift: float, limits: Any, lo_eV: float | None, hi_eV: float | None,
                   hits: list[str], not_significant: bool, region_line: str = "") -> list[str]:  # fmt: skip
    """The full constraint list of one component, for the hover of its Status cell (energies on the axis shown); round 1122f: its
    line first."""
    out: list[str] = [line_detail(c, region_line)] if region_line else []
    ref = model.by_id(c.center_ref) if c.center_ref else None
    if ref is not None:
        out.append(f"Centre: linked, = {component_label(ref)} {_signed(c.center_offset)} eV"
                   + (" (the 2p1/2 partner follows through the splitting)" if c.doublet else ""))  # fmt: skip
    elif c.fix_center:
        out.append(f"Centre: locked at {c.center + shift:.2f} eV")
    elif c.center_min is not None and c.center_max is not None:
        out.append(f"Centre: free within ± {(c.center_max - c.center_min) / 2:.2g} eV of {(c.center_min + c.center_max) / 2 + shift:.2f} eV "
                   f"({c.center_min + shift:.2f}–{c.center_max + shift:.2f} eV)")  # fmt: skip
    elif lo_eV is not None and hi_eV is not None:
        out.append(f"Centre: free in the fit range ({lo_eV + shift:.2f}–{hi_eV + shift:.2f} eV)")
    else:
        out.append("Centre: free")
    if shared_fwhm_anchor(model) is not None:
        out.append("FWHM: one FWHM shared by the whole region")
    elif c.fwhm_ref and model.by_id(c.fwhm_ref) is not None:
        out.append(f"FWHM: linked, = {component_label(model.by_id(c.fwhm_ref))}")  # type: ignore[arg-type]
    elif c.fix_fwhm:
        out.append(f"FWHM: locked at {c.fwhm:.3f} eV")
    else:
        a, b = fwhm_bounds(c, limits)
        own = c.fwhm_min is not None or c.fwhm_max is not None
        out.append(f"FWHM: free between {a:.3g} and {b:.3g} eV ({'this component' if own else 'the project limits'})")
    out.append(f"% Lorentzian: {'fixed' if c.fix_mix else 'free'} ({c.mix:.0f})")
    ref = model.by_id(c.area_ref) if c.area_ref else None
    if ref is not None:
        out.append(f"Area: linked, = {c.area_ratio:.3g} × {component_label(ref)}"
                   + (" (the doublet's own partner ratio is kept)" if c.doublet else ""))  # fmt: skip
    elif c.fix_area:
        out.append("Area: fixed")
    else:
        out.append("Area: free, ≥ 0")
    if c.shape == "la":
        out.append(f"LA line shape: α {c.la_alpha:.2f} · β {c.la_beta:.2f} · m {c.la_m:.2f} eV")
    if hits:
        out.append("⚠ At limit: " + ", ".join(hits) + " (the fitted value sits on its bound, within 0.001 eV)")
    if not_significant:
        out.append("Not significant: its area is below 3σ of itself")
    return out


def status_cell(model: FitModel, c: Any, shift: float, limits: Any, lo_eV: float | None, hi_eV: float | None,
                hits: list[str], not_significant: bool, region_line: str = "") -> str:  # fmt: skip
    """The HTML of one Status cell: the short line (flags amber) with the full constraint list as its hover."""
    parts, flags = status_parts(model, c, hits, not_significant, region_line)
    full = "\n".join(status_details(model, c, shift, limits, lo_eV, hi_eV, hits, not_significant, region_line))
    bits = [html.escape(x) for x in parts]
    bits += [AMBER_SPAN.format(cls="kabal-xps-fit-at-limit" if "⚠" in f else "kabal-xps-fit-not-sig", text=html.escape(f)) for f in flags]
    return f"<span class='kabal-xps-fit-status' title='{html.escape(full, quote=True)}'>{' · '.join(bits)}</span>"


class FitStep:
    """The widgets of step ③ and their callbacks; ``section`` gives the store, the sample, the region and the axis shown."""

    def __init__(self, section: XpsSection) -> None:
        self.s = section
        self.model = FitModel()
        self.result: dict[str, Any] | None = None
        self.stale = False
        self.stale_why: str | None = None
        self.selected: str | None = None
        self._state_names: list[str] = []
        self.latex_names: list[str] = []
        self._library: list[StateName] = []
        self._loading = False
        self.last_seed_note = ""

        # ---- round 1122g toolbar: Fit is the one primary action; the other actions are outline buttons; the project tables and the
        # Constraints view are quiet text buttons; Remove all sits in the ⋯ menu behind a confirm
        out = {"margin": 0, "stylesheets": [OUTLINE_CSS]}
        quiet = {"margin": 0, "stylesheets": [QUIET_CSS]}
        self.fit_btn = pn.widgets.Button(name="Fit", button_type="primary", margin=0, stylesheets=[PRIMARY_CSS], css_classes=["kabal-xps-fit-run"],
                                         description=CONTROL_HELP["fit"])  # fmt: skip
        self.detect_btn = pn.widgets.Button(name="Detect peaks", css_classes=["kabal-xps-fit-detect"], description=CONTROL_HELP["detect"], **out)
        self.add_btn = pn.widgets.Button(name="+ Add", css_classes=["kabal-xps-fit-add"], description=CONTROL_HELP["add"], **out)
        self.weak = pn.widgets.Checkbox(name="Weak signal", value=False, margin=(0, 0, 0, 4), css_classes=["kabal-xps-fit-weak"],
                                        stylesheets=[".bk-input-group { display: flex; align-items: center; height: 32px; }"])  # fmt: skip
        self.place_btn = pn.widgets.Toggle(name="Place peak", value=False, button_type="default", css_classes=["kabal-xps-fit-place"],
                                           **out)  # fmt: skip
        self.doublets_btn = pn.widgets.Button(name="Doublet table…", css_classes=["kabal-xps-fit-doublets"], description=CONTROL_HELP["doublets"],
                                              **quiet)  # fmt: skip
        self.next_btn = pn.widgets.Button(name="Next: ④ Quantify →", button_type="primary", margin=0, visible=False, stylesheets=[PRIMARY_CSS],
                                          css_classes=["kabal-xps-fit-next"])  # fmt: skip
        self.states_btn = pn.widgets.Button(name="Chemical states…", css_classes=["kabal-xps-fit-states"], description=CONTROL_HELP["states"],
                                            **quiet)  # fmt: skip
        # round 1122d: the constraint columns of the components table, hidden by default; the choice is kept for the session
        self.constraints_btn = pn.widgets.Button(name=CONSTRAINTS_CLOSED, css_classes=["kabal-xps-fit-constraints"],
                                                 description="Show or hide the constraint columns of the components table", **quiet)  # fmt: skip
        self.show_constraints = False
        self.more_menu = pn.widgets.MenuButton(name="⋯", items=[(MENU_CLEAR, "clear")], margin=0, button_type="light", width=48,
                                               stylesheets=[MENU_CSS], css_classes=["kabal-xps-fit-more"])  # fmt: skip
        # "Remove all" is the confirm of the ⋯ menu's entry (red, in a second step)
        self.clear_btn = pn.widgets.Button(name="Remove all", margin=(0, 8, 0, 0), stylesheets=[DANGER_CSS], css_classes=["kabal-xps-fit-clear"])
        self.clear_cancel = pn.widgets.Button(name="Cancel", margin=0, stylesheets=[OUTLINE_CSS], css_classes=["kabal-xps-fit-clear-cancel"])
        self.clear_ask_text = pn.pane.HTML("", margin=(0, 0, 8, 0), sizing_mode="stretch_width")
        self.clear_ask = pn.Column(
            self.clear_ask_text, pn.Row(self.clear_btn, self.clear_cancel, margin=0), visible=False, margin=(8, 0, 0, 0),
            sizing_mode="stretch_width", css_classes=["kabal-xps-fit-clear-ask"],
            styles={"background": "#fef2f2", "border": "1px solid #fecaca", "border-radius": "8px", "padding": "8px 12px"},
        )  # fmt: skip
        # 2026-11-21 (third round): components from the chemical-state library, centres within ± the window
        self.seed_btn = pn.widgets.Button(name="Seed from chemical states", css_classes=["kabal-xps-fit-seed"], description=CONTROL_HELP["seed"],
                                          **out)  # fmt: skip
        self.seed_window = pn.widgets.FloatInput(
            name="", value=SEED_WINDOW_EV, start=0.05, end=SEED_WINDOW_MAX_EV, step=0.05, width=80, margin=0,
            css_classes=["kabal-xps-fit-window"], description="± window: a seeded centre stays within ± this many eV of its library energy",
            stylesheets=[".bk-input { height: 28px !important; }"],
        )  # fmt: skip
        self._ask_go: Any = None
        # round 1122c: which library states to seed; round 1122g: chips grouped by line with a small popover (All / None)
        self.seed_choose = StatePicker("kabal-xps-fit-seed-states", sep=SEED_SEP)
        self.seed_choose_box = pn.Column(
            pn.FlexBox(
                pn.pane.HTML(GROUP_LABEL.format("Chemical states to seed"), margin=(0, 4, 0, 0)), self.seed_choose.panel,
                margin=0, flex_wrap="nowrap", align_items="flex-start", sizing_mode="stretch_width", gap="8px",
            ),
            pn.FlexBox(pn.pane.HTML(GROUP_LABEL.format("± window (eV)"), margin=(0, 4, 0, 0)), self.seed_window,
                       margin=(8, 0, 0, 0), align_items="center", gap="8px"),
            _help("seed_choose"), margin=0, sizing_mode="stretch_width", visible=False, css_classes=["kabal-xps-fit-seed-choose"],
        )  # fmt: skip
        self._seed_choice: dict[tuple[str, str], list[str]] = {}
        self._seed_note_ctx: tuple[str, str] | None = None
        self.seed_note = pn.pane.HTML("", margin=(4, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-xps-fit-seed-note"])
        # round 1124: cosmetic notes (how the library was read, a spelling that differs) are folded here, closed by default
        self._seed_items: list[tuple[str, str]] = []  # (kind "note" | "warn", text) of the last seed / this region's library match
        self._fit_notes: list[str] = []  # cosmetic messages of the fit checks
        self.notes_card = pn.Card(
            self.seed_note, title="Notes (0)", collapsed=True, visible=False, sizing_mode="stretch_width", margin=(8, 0, 0, 0),
            css_classes=["kabal-xps-fit-notes"], header_background="#ffffff", active_header_background="#ffffff",
            styles={"border": "1px solid #e3e1dc", "border-radius": "8px", "box-shadow": "none"}, button_css_classes=["kabal-xps-fit-notes-toggle"],
        )  # fmt: skip
        self.seed_fallback_text = pn.pane.HTML("", margin=(4, 8, 0, 0), sizing_mode="stretch_width")
        self.seed_fallback_use = pn.widgets.Button(name="Use", button_type="primary", margin=(4, 8, 0, 0),
                                                   css_classes=["kabal-xps-fit-seed-fallback-use"])  # fmt: skip
        self.seed_fallback_cancel = pn.widgets.Button(name="Cancel", button_type="light", margin=(4, 0, 0, 0),
                                                      css_classes=["kabal-xps-fit-seed-fallback-cancel"])  # fmt: skip
        self.seed_fallback = pn.Column(
            self.seed_fallback_text, pn.Row(self.seed_fallback_use, self.seed_fallback_cancel, margin=0), visible=False,
            margin=(8, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-xps-fit-seed-fallback"],
            styles={"background": "#fef3c7", "border": "1px solid #f59e0b", "border-radius": "8px", "padding": "8px"},
        )  # fmt: skip
        self.buttons_help = pn.pane.HTML(
            "".join(HELP.format(html.escape(CONTROL_HELP[k])) for k in ("fit", "detect", "weak", "seed", "add", "place", "clear",
                                                                         "doublets", "states")),
            margin=(8, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-xps-fit-help", "kabal-help"], styles={"max-width": "72ch"},
        )  # fmt: skip
        self.table = pn.widgets.Tabulator(
            pd.DataFrame(columns=TABLE_COLUMNS), show_index=False, selectable=1, sizing_mode="stretch_width", theme="simple",
            editors=self._table_editors([]), layout="fit_columns", margin=(16, 0, 0, 0), hidden_columns=[*CONSTRAINT_COLUMNS, "Line"],
            widths={**TABLE_WIDTHS, TRASH_COLUMN: 36}, stylesheets=[TABLE_CSS], buttons={TRASH_COLUMN: TRASH_CELL}, titles={TRASH_COLUMN: ""},
            # column sorting is on: rows carry their component id as the DataFrame index (2026-11-23), so a sorted table edits, selects
            # and removes the right component (see cid_at)
            css_classes=["kabal-xps-fit-table"], header_tooltips={
                "State": "Chemical state: the species this component stands for (your project's list: Chemical states…)",
                "Centre (eV)": "Binding energy of the peak (the 2p3/2 of a doublet)", "FWHM (eV)": "Full width at half maximum",
                "% Lor.": "% Lorentzian: 0 = Gaussian, 100 = Lorentzian; 30 = GL(30)", "Area": "Fitted area (both partners of a doublet)",
                "± 1σ": "Standard uncertainty of the area from the fit",
                "Status": "Constraints in short (links, locks) and flags: ⚠ at limit, not significant; hover a cell for the full list",
                "± eV": "Centre window: the centre stays within ± this of its library energy (empty = anywhere in the fit range)",
                "FWHM min": "Smallest FWHM this component may take (empty = the project's limit)",
                "FWHM max": "Largest FWHM this component may take (empty = the project's limit)",
                "FWHM lock": "Keep this FWHM fixed during the fit",
                "FWHM link": "own FWHM, the same FWHM as another component, or one FWHM shared by the whole region",
                "Centre link": "free (within ± eV), locked (fixed value) or → another component: this centre = that centre + ΔBE "
                "(for a doublet, the main peak; the partner follows through the splitting)",
                "ΔBE (eV)": "Offset of a linked centre: this centre − the centre it follows",
                "Area link": "own area, or → another component: this area = k × that area (a doublet's own partner ratio is kept)",
                "Area k": "Ratio of a linked area: this area ÷ the area it follows",
                "Line": "The core line of this component (Lines in this region); its singlet / doublet follows that line",
                "Peak type": "Singlet or doublet as the component's line says (s: singlet; p, d, f: the Doublet table row), or set by hand",
            }, formatters={"Status": {"type": "html"}, "FWHM lock": {"type": "tickCross"}},
        )  # fmt: skip
        self.table_help = _help("table")
        # round 1122f: the lines inside this region's window; round 1122g: chips + "Add line ▾" (no free typing) + Automatic
        self.lines_editor = LinesEditor("kabal-xps-fit-lines", lambda lines: self.s._safe(lambda: self._set_lines(lines)))
        self.lines_row = pn.Column(self.lines_editor.panel, margin=(16, 0, 0, 0), sizing_mode="stretch_width")
        self.region_lines: list[str] = []
        self.region_line = ""
        self.undo = UndoToast("kabal-xps-fit-undo")

        # ---- details of the selected component (round 1122g: a tidy grid; row 1 = state and line shape, then the constraints in two
        # columns: centre, FWHM, area, doublet)
        self.detail_title = pn.pane.HTML("", margin=0, sizing_mode="stretch_width", css_classes=["kabal-xps-fit-detail-title"])
        self.remove_btn = pn.widgets.Button(name="", icon=TRASH_SVG, margin=0, stylesheets=[ICON_BUTTON_CSS], css_classes=["kabal-xps-fit-remove"],
                                            description="Remove this component (Undo for 5 s)")  # fmt: skip
        self.state_select = pn.widgets.Select(
            name="Chemical state", options=[NO_STATE], width=220, margin=0, css_classes=["kabal-xps-fit-state"],
            stylesheets=[HIDE_LABEL_CSS],
        )  # fmt: skip
        self.suggest_text = pn.pane.HTML("", margin=0, css_classes=["kabal-xps-fit-suggest"], styles={"max-width": "60ch"})
        self.suggest_use = pn.widgets.Button(name="Use", margin=0, visible=False, stylesheets=[OUTLINE_CSS], css_classes=["kabal-xps-fit-suggest-use"])
        self._suggested: str | None = None
        self.shape = pn.widgets.RadioButtonGroup(
            name="Shape", options={v: k for k, v in SHAPE_LABELS.items()}, value=DEFAULT_SHAPE, margin=0,
            css_classes=["kabal-xps-fit-shape"], stylesheets=[SEGMENTED_CSS],
        )  # fmt: skip
        self.fix_mix = pn.widgets.Checkbox(name="fix % Lorentzian", value=True, margin=0, css_classes=["kabal-xps-fit-fix-mix"])
        # 2026-11-21 (third round): the LA line shape's parameters (shown for an LA component), each fitted or fixed
        la_in = {"step": 0.05, "width": 110, "margin": (4, 4, 0, 0)}
        self.la_alpha = pn.widgets.FloatInput(name="α (high-BE side)", start=LA_EXP_BOUNDS[0], end=LA_EXP_BOUNDS[1], css_classes=["kabal-xps-fit-la-alpha"], **la_in)
        self.la_beta = pn.widgets.FloatInput(name="β (low-BE side)", start=LA_EXP_BOUNDS[0], end=LA_EXP_BOUNDS[1], css_classes=["kabal-xps-fit-la-beta"], **la_in)
        self.la_m = pn.widgets.FloatInput(name="m: Gaussian FWHM (eV)", start=LA_M_BOUNDS[0], end=LA_M_BOUNDS[1], css_classes=["kabal-xps-fit-la-m"], **la_in)
        self.fix_la_alpha = pn.widgets.Checkbox(name="fix", margin=(30, 12, 0, 0), css_classes=["kabal-xps-fit-la-fix-alpha"])
        self.fix_la_beta = pn.widgets.Checkbox(name="fix", margin=(30, 12, 0, 0), css_classes=["kabal-xps-fit-la-fix-beta"])
        self.fix_la_m = pn.widgets.Checkbox(name="fix", margin=(30, 12, 0, 0), css_classes=["kabal-xps-fit-la-fix-m"])
        self.la_row = pn.Column(
            pn.FlexBox(pn.Row(self.la_alpha, self.fix_la_alpha, margin=0), pn.Row(self.la_beta, self.fix_la_beta, margin=0),
                       pn.Row(self.la_m, self.fix_la_m, margin=0), margin=0, styles={"flex-wrap": "wrap"}),
            _help("la"), margin=(8, 0, 0, 0), sizing_mode="stretch_width", visible=False, css_classes=["kabal-xps-fit-la"],
        )  # fmt: skip
        sel = {"width": 170, "margin": (0, 8, 0, 0)}
        self.center_mode = pn.widgets.RadioButtonGroup(
            name="Centre", options=list(CENTER_MODES), value=CENTER_FREE, margin=0, stylesheets=[SEGMENTED_CSS],
            css_classes=["kabal-xps-fit-center-mode"],
        )  # fmt: skip
        self.center_ref = pn.widgets.Select(name="Follows", options=[OWN], css_classes=["kabal-xps-fit-center-ref"], **sel)
        self.center_offset = pn.widgets.FloatInput(name="Offset (eV)", value=0.0, step=0.1, width=100, margin=0)
        self.center_link_row = pn.Row(self.center_ref, self.center_offset, margin=(8, 0, 0, 0), visible=False)
        # round 1124: the range a free centre may take (the same bound as the table's "± eV"), here as Min / Max or ± a half-width
        rng = {"width": 90, "margin": (0, 8, 0, 0)}
        self.center_lo = pn.widgets.TextInput(name="Min (eV)", css_classes=["kabal-xps-fit-center-min"], placeholder="any", **rng)
        self.center_hi = pn.widgets.TextInput(name="Max (eV)", css_classes=["kabal-xps-fit-center-max"], placeholder="any", **rng)
        self.center_win = pn.widgets.TextInput(name="or ± (eV)", css_classes=["kabal-xps-fit-center-window"], placeholder="any", **rng)
        self.center_range_row = pn.Column(
            pn.Row(self.center_lo, self.center_hi, self.center_win, margin=0), _help("center_range"), margin=(8, 0, 0, 0),
            css_classes=["kabal-xps-fit-center-range"],
        )  # fmt: skip
        self.comp_fwhm_lo = pn.widgets.TextInput(name="Min (eV)", width=90, margin=(0, 8, 0, 0), css_classes=["kabal-xps-fit-comp-fwhm-min"])
        self.comp_fwhm_hi = pn.widgets.TextInput(name="Max (eV)", width=90, margin=(0, 8, 0, 0), css_classes=["kabal-xps-fit-comp-fwhm-max"])
        self.fix_fwhm = pn.widgets.Checkbox(name="locked", margin=(24, 0, 0, 0), css_classes=["kabal-xps-fit-fix-fwhm"])
        self.fwhm_ref = pn.widgets.Select(name="Equals", options=[OWN], css_classes=["kabal-xps-fit-fwhm-ref"], **sel)
        self.area_ref = pn.widgets.Select(name="Follows", options=[OWN], css_classes=["kabal-xps-fit-area-ref"], **sel)
        self.area_ratio = pn.widgets.FloatInput(name="× ratio", value=1.0, step=0.1, start=0.0, width=90, margin=0)
        self.fix_area = pn.widgets.Checkbox(name="fixed", margin=(8, 0, 0, 0), css_classes=["kabal-xps-fit-fix-area"])
        self.doublet = pn.widgets.Checkbox(name="Doublet", margin=0, css_classes=["kabal-xps-fit-doublet"])
        self.doublet_info = pn.pane.HTML("", margin=(4, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-xps-fit-doublet-info"])
        # "Fix splitting from another fit" (answer of 2026-11-17)
        self.split_from = pn.widgets.Select(name="Splitting from another fit", options={}, width=300, margin=(8, 8, 0, 0),
                                            css_classes=["kabal-xps-fit-split-from"])  # fmt: skip
        self.split_all = pn.widgets.Checkbox(name="all doublets of this region", value=True, margin=(8, 8, 0, 0))
        self.split_fix = pn.widgets.Button(name="Fix splitting", margin=(8, 8, 0, 0), stylesheets=[OUTLINE_CSS], css_classes=["kabal-xps-fit-split-fix"])
        self.split_table = pn.widgets.Button(name="Back to the doublet table", margin=(8, 0, 0, 0), stylesheets=[QUIET_CSS],
                                             css_classes=["kabal-xps-fit-split-table"])  # fmt: skip
        self.split_row = pn.Column(
            self.split_from, pn.Row(self.split_all, margin=0), pn.Row(self.split_fix, self.split_table, margin=0, styles={"flex-wrap": "wrap"}),
            _help("split_from"), margin=0, sizing_mode="stretch_width", visible=False,
        )  # fmt: skip
        self._split_sources: dict[str, dict] = {}

        def cell(title: str, *objs: Any, css: str = "") -> pn.Column:
            return pn.Column(pn.pane.HTML(GROUP_LABEL.format(title), margin=(0, 0, 4, 0)), *objs, margin=0,
                             css_classes=[f"kabal-xps-fit-cell-{css}"] if css else [],
                             styles={"flex": "1 1 300px", "min-width": "0", "box-sizing": "border-box"})  # fmt: skip

        grid = {"margin": (16, 0, 0, 0), "flex_wrap": "wrap", "sizing_mode": "stretch_width", "gap": "16px 24px"}
        self.advanced = pn.FlexBox(
            cell("Centre", self.center_mode, self.center_link_row, self.center_range_row, _help("center_link"), css="centre"),
            cell("FWHM", pn.Row(self.comp_fwhm_lo, self.comp_fwhm_hi, self.fix_fwhm, margin=0), pn.Row(self.fwhm_ref, margin=(8, 0, 0, 0)),
                 _help("fwhm_link"), css="fwhm"),
            cell("Area", pn.Row(self.area_ref, self.area_ratio, margin=0), self.fix_area, _help("area_link"), css="area"),
            cell("Doublet", self.doublet, self.doublet_info, _help("doublet"), self.split_row, css="doublet"),
            css_classes=["kabal-xps-fit-advanced"], **grid,
        )  # fmt: skip
        # round 1124: the constraints (centre range and links, FWHM, area, doublet) are advanced: collapsed until asked for
        self.advanced_card = pn.Card(
            self.advanced, _help("fixed"), title="Advanced constraints", collapsed=True, sizing_mode="stretch_width", margin=(16, 0, 0, 0),
            css_classes=["kabal-xps-fit-advanced-card"], header_background="#ffffff", active_header_background="#ffffff",
            styles={"border": "1px solid #e3e1dc", "border-radius": "8px", "box-shadow": "none"},
            button_css_classes=["kabal-xps-fit-advanced-toggle"],
        )  # fmt: skip
        self.details = pn.Column(
            pn.Row(self.detail_title, pn.layout.HSpacer(), self.remove_btn, margin=0, sizing_mode="stretch_width",
                   styles={"align-items": "center"}),
            pn.FlexBox(
                cell("Chemical state", pn.Row(self.state_select, self.suggest_use, margin=0, styles={"gap": "8px", "align-items": "center"}),
                     self.suggest_text, _help("state"), css="state"),
                cell("Line shape", pn.Row(self.shape, self.fix_mix, margin=0, styles={"gap": "12px", "align-items": "center", "flex-wrap": "wrap"}),
                     _help("shape"), css="shape"),
                **grid,
            ),
            self.la_row, self.advanced_card,
            margin=(16, 0, 0, 0), sizing_mode="stretch_width", visible=False, css_classes=["kabal-xps-fit-details"], styles=CARD,
        )  # fmt: skip
        self.metrics = pn.pane.HTML("", margin=0, sizing_mode="stretch_width", css_classes=["kabal-xps-fit-metrics"])
        self.warn_line = pn.pane.HTML("", margin=(8, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-xps-fit-warnings"])
        self.models = pn.widgets.RadioBoxGroup(
            name="Models tried", options=[], inline=False, margin=(2, 0, 0, 0), css_classes=["kabal-xps-fit-models"]
        )
        self.models_info = pn.pane.HTML("", margin=(2, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-xps-fit-models-info"])
        self.models_box = pn.Column(
            pn.pane.HTML(GROUP_LABEL.format("Models tried by Detect peaks"), margin=(16, 0, 0, 0)), self.models,
            self.models_info, _help("models"), margin=0, sizing_mode="stretch_width", visible=False, css_classes=["kabal-xps-fit-models-box"],
        )  # fmt: skip
        self._model_n: dict[str, int] = {}
        lim = FitLimits()
        self.fwhm_min = pn.widgets.FloatInput(
            name="Smallest FWHM (eV)", value=lim.fwhm_min, step=0.1, start=0.01, width=140, margin=(0, 8, 0, 0),
            css_classes=["kabal-xps-fit-fwhm-min"],
        )  # fmt: skip
        self.fwhm_max = pn.widgets.FloatInput(
            name="Largest FWHM (eV)", value=lim.fwhm_max, step=0.5, start=0.1, width=140, margin=(0, 8, 0, 0),
            css_classes=["kabal-xps-fit-fwhm-max"],
        )  # fmt: skip
        self.limits_row = pn.Column(
            pn.pane.HTML(GROUP_LABEL.format("Settings: FWHM limits of this project"), margin=(16, 0, 4, 0)),
            pn.Row(self.fwhm_min, self.fwhm_max, margin=0), _help("limits"), margin=0, sizing_mode="stretch_width",
            css_classes=["kabal-xps-fit-limits"],
        )  # fmt: skip
        self.quality_header = pn.pane.HTML(verdict_header("none", ""), margin=0, sizing_mode="stretch_width",
                                           css_classes=["kabal-xps-fit-quality-header"])  # fmt: skip
        self.quality = pn.Card(
            self.metrics, self.models_box, self.limits_row, header=self.quality_header, collapsed=True, sizing_mode="stretch_width",
            margin=(16, 0, 0, 0), css_classes=["kabal-xps-fit-quality"], header_background="#ffffff", active_header_background="#ffffff",
            styles={"border": "1px solid #e3e1dc", "border-radius": "8px", "box-shadow": "none", "flex": "1 1 auto", "min-width": "0"},
            button_css_classes=["kabal-xps-fit-quality-toggle"],
        )  # fmt: skip
        # round 1124 night: "Diagnose residual" beside the Fit quality card; its ranked list sits under it (advisory, Apply to use)
        self.diagnose = DiagnosePanel(self)
        self.quality_row = pn.FlexBox(
            self.quality, pn.Column(self.diagnose.button, margin=(16, 0, 0, 0)), margin=0, flex_wrap="nowrap", align_items="flex-start",
            gap="8px", sizing_mode="stretch_width", css_classes=["kabal-xps-fit-quality-row"],
        )  # fmt: skip

        # ---- the doublet table (project setting)
        self.doublet_table = pn.widgets.Tabulator(
            pd.DataFrame(columns=DOUBLET_COLUMNS), show_index=False, sizing_mode="stretch_width", theme="simple",
            editors={"FWHM": {"type": "list", "values": list(FWHM_POLICIES)}}, layout="fit_columns",
            header_tooltips={
                "Splitting": "Spin-orbit splitting in eV: the 2p1/2 sits this far above the 2p3/2 (start value when Min / Max are set)",
                "Min (eV)": "Lowest splitting the fit may use (empty = fixed splitting)",
                "Max (eV)": "Highest splitting the fit may use (empty = fixed splitting)",
                "Area ratio": "Area of the 2p1/2 / area of the 2p3/2 (0.5 = 2:1)",
                "FWHM": "shared = both partners have one FWHM; separate = the 2p1/2 may be broader",
                "Max ×": "With a separate FWHM: the largest FWHM(2p1/2) / FWHM(2p3/2)",
            },
            css_classes=["kabal-xps-doublet-table"],
        )  # fmt: skip
        self.doublet_add = pn.widgets.Button(name="+ Line", button_type="light", margin=(6, 8, 0, 0))
        self.doublet_save = pn.widgets.Button(name="Save", button_type="primary", margin=(6, 8, 0, 0), css_classes=["kabal-xps-doublet-save"])
        self.doublet_reset = pn.widgets.Button(name="Factory values", button_type="light", margin=(6, 8, 0, 0))
        self.doublet_close = pn.widgets.Button(name="Close", button_type="light", margin=(6, 0, 0, 0))
        self._doublet_plan: list[dict[str, Any]] = []
        self.doublet_ask_text = pn.pane.HTML("", margin=(0, 0, 4, 0), sizing_mode="stretch_width")
        self.doublet_scope = pn.widgets.RadioBoxGroup(name="Apply to", options={}, inline=True, margin=(0, 0, 4, 0),
                                                      css_classes=["kabal-xps-doublet-scope"])  # fmt: skip
        self.doublet_apply = pn.widgets.Button(name="Apply", margin=(0, 8, 0, 0), stylesheets=[OUTLINE_CSS], css_classes=["kabal-xps-doublet-apply"])
        self.doublet_keep = pn.widgets.Button(name="Keep fits as they are", margin=0, stylesheets=[QUIET_CSS],
                                              css_classes=["kabal-xps-doublet-keep"])  # fmt: skip
        self.doublet_ask = pn.Column(
            self.doublet_ask_text, self.doublet_scope, pn.Row(self.doublet_apply, self.doublet_keep, margin=0), visible=False,
            margin=(8, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-xps-doublet-ask"],
            styles={"background": "#fef3c7", "border": "1px solid #f59e0b", "border-radius": "8px", "padding": "8px 12px"},
        )  # fmt: skip
        self.doublet_popover = pn.Column(
            pn.pane.HTML("<div style='font-size:14px; font-weight:700; color:#1f3a5f;'>Doublet table (this project)</div>", margin=0),
            self.doublet_table, _help("doublet_table"),
            pn.Row(self.doublet_add, self.doublet_save, self.doublet_reset, self.doublet_close, margin=0), self.doublet_ask,
            visible=False, sizing_mode="stretch_width", margin=(8, 0, 0, 0), css_classes=["kabal-xps-doublet-popover"],
            styles={"background": "#ffffff", "border": "1px solid #e3e1dc", "border-radius": "8px", "padding": "10px",
                    "box-shadow": "0 8px 24px rgba(15, 23, 42, 0.12)", "max-height": "none"},
        )  # fmt: skip

        # ---- the chemical-state names (project setting)
        self.state_table = pn.widgets.Tabulator(
            pd.DataFrame(columns=STATE_COLUMNS), show_index=False, sizing_mode="stretch_width", theme="simple", layout="fit_columns",
            css_classes=["kabal-xps-state-table"], groupby=["Line", "Group"],  # round 1124: by line, then by group
            configuration={"groupHeader": STATE_GROUP_HEADER_JS},  # "O 1s" / "O 1s · V", never "Line: O 1s, Group:" (round 1124 night)
            header_tooltips={
                "Name": "As you want it shown, plain text (e.g. PS4^3-, Li2S, TiO2, Ti-O): subscripts and charges are typeset for you",
                "Line": "The line of the energy (e.g. O 1s); required with an energy. The same name may have one row per line; "
                "two names of one line may share an energy",
                "Group": "Optional: the element or phase this entry belongs to (V, Ti, CEI, electrolyte …); it sorts the list and the seed checklist",
                "BE (eV)": "Optional: a reference binding energy (calibrated axis) you take from the literature or a reference sample",
                "Source": "Required with an energy: where it comes from (paper, reference sample, NIST SRD 20 entry …)",
                "Note": "Optional",
            },
        )  # fmt: skip
        self.state_filter = pn.widgets.TextInput(name="Filter", placeholder="Filter by name, line, group or source", margin=(8, 0, 0, 0),
                                                 width=320, css_classes=["kabal-xps-state-filter"], stylesheets=[HIDE_LABEL_CSS])  # fmt: skip
        self.state_table.add_filter(pn.bind(self._state_filter, text=self.state_filter))
        self.nist_link = pn.pane.HTML(
            HELP.format(f"Reference energies: <a href='{NIST_XPS_URL}' target='_blank' rel='noopener'>{NIST_XPS_LABEL}</a> "
                        "(choose “Data for One Element”). No chemical-state energy is built into the app."),
            margin=(4, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-xps-nist-link"],
        )  # fmt: skip
        self.state_add = pn.widgets.Button(name="+ Name", button_type="light", margin=(6, 8, 0, 0), css_classes=["kabal-xps-state-add"])
        self.state_save = pn.widgets.Button(name="Save", button_type="primary", margin=(6, 8, 0, 0), css_classes=["kabal-xps-state-save"])
        self.state_close = pn.widgets.Button(name="Close", button_type="light", margin=(6, 0, 0, 0))
        self.state_popover = pn.Column(
            pn.pane.HTML("<div style='font-size:14px; font-weight:700; color:#1f3a5f;'>Chemical states (this project)</div>", margin=0),
            self.state_filter, self.state_table, _help("state_list"), self.nist_link, pn.Row(self.state_add, self.state_save, self.state_close, margin=0),
            visible=False, sizing_mode="stretch_width", margin=(8, 0, 0, 0), css_classes=["kabal-xps-state-popover"],
            styles={"background": "#ffffff", "border": "1px solid #e3e1dc", "border-radius": "8px", "padding": "10px",
                    "box-shadow": "0 8px 24px rgba(15, 23, 42, 0.12)"},
        )  # fmt: skip

        self.detect_ask_text = pn.pane.HTML("", margin=(4, 8, 0, 0), sizing_mode="stretch_width")
        self.detect_replace = pn.widgets.Button(name="Replace", button_type="primary", margin=(4, 8, 0, 0),
                                                css_classes=["kabal-xps-fit-detect-replace"])  # fmt: skip
        self.detect_cancel = pn.widgets.Button(name="Cancel", button_type="light", margin=(4, 0, 0, 0))
        self.detect_ask = pn.Column(
            self.detect_ask_text, pn.Row(self.detect_replace, self.detect_cancel, margin=0), visible=False, margin=(8, 0, 0, 0),
            sizing_mode="stretch_width", css_classes=["kabal-xps-fit-detect-ask"],
            styles={"background": "#fef3c7", "border": "1px solid #f59e0b", "border-radius": "8px", "padding": "8px"},
        )  # fmt: skip

        # round 1122c: fit templates; round 1122g: one compact row, applied to this sample only ("Apply this fit model to ticked samples"
        # and "Choose samples…" left the Experiment view; Compare keeps its own card for the samples in Compare)
        self.templates = FitTemplateBox(self._template_ctx, after=self._after_batch, can_save=True)
        # round 1122g: the colours of the chemical states (shown with the plot's "✎ Edit legend" mode; also in Style)
        self.colors_box = pn.Column(margin=(16, 0, 0, 0), sizing_mode="stretch_width", visible=False, css_classes=["kabal-xps-fit-colors"],
                                    styles=CARD)  # fmt: skip
        self._color_pickers: dict[str, Any] = {}
        # two groups: the actions (left) and the quiet settings (right); when the card is narrow the settings group wraps as a whole
        # round 1124: ONE row of primary actions (Fit, Detect peaks, Seed, + Add, Place peak, ⋯); the quiet options (Weak signal, the two
        # project tables, the constraint columns) sit on a second, smaller row
        actions = pn.FlexBox(self.fit_btn, self.detect_btn, self.seed_btn, self.add_btn, self.place_btn, self.more_menu, margin=0,
                             flex_wrap="wrap", align_items="center", gap="8px", css_classes=["kabal-xps-fit-actions"])  # fmt: skip
        settings = pn.FlexBox(self.weak, self.doublets_btn, self.states_btn, self.constraints_btn, margin=0, flex_wrap="wrap",
                              align_items="center", gap="4px 8px", css_classes=["kabal-xps-fit-settings"])  # fmt: skip
        self.toolbar = pn.Column(
            actions, pn.Column(settings, margin=(8, 0, 0, 0), sizing_mode="stretch_width"), margin=0,
            sizing_mode="stretch_width", css_classes=["kabal-xps-fit-toolbar"],
        )  # fmt: skip
        self.panel = pn.Column(
            self.toolbar, self.buttons_help, self.detect_ask, self.clear_ask, self.doublet_popover, self.state_popover,
            pn.Column(self.seed_choose_box, self.seed_fallback, margin=(16, 0, 0, 0), sizing_mode="stretch_width"),
            self.lines_row,
            self.table, self.table_help, self.details, self.quality_row, self.diagnose.panel, self.warn_line, self.notes_card, self.templates.panel,
            self.colors_box, self.undo.panel,
            margin=(16, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-xps-step-fit"],
        )  # fmt: skip

        self.detect_btn.on_click(lambda _e: self.s._safe(self.ask_detect))
        self.detect_replace.on_click(lambda _e: self.s._safe(self._ask_go or self.detect))
        self.seed_btn.on_click(lambda _e: self.s._safe(self.ask_seed))
        self.seed_window.param.watch(lambda _e: self.s._safe(self._on_window_edit), "value")
        self.seed_choose.param.watch(lambda _e: self._remember_choice(), "value")
        self.seed_fallback_use.on_click(lambda _e: self.s._safe(lambda: self.ask_seed(by_energy=True)))
        self.seed_fallback_cancel.on_click(lambda _e: setattr(self.seed_fallback, "visible", False))
        self.detect_cancel.on_click(lambda _e: setattr(self.detect_ask, "visible", False))
        self.place_btn.param.watch(lambda _e: self.s._safe(self._on_place_toggle), "value")
        self.add_btn.on_click(lambda _e: self.s._safe(self.add_component))
        self.fit_btn.on_click(lambda _e: self.s._safe(self.run_fit))
        self.more_menu.on_click(lambda e: self.s._safe(lambda: self._on_menu(e.new)))
        self.clear_btn.on_click(lambda _e: self.s._safe(self.clear))
        self.clear_cancel.on_click(lambda _e: setattr(self.clear_ask, "visible", False))
        self.doublets_btn.on_click(lambda _e: self.s._safe(self.toggle_doublet_table))
        self.doublet_close.on_click(lambda _e: setattr(self.doublet_popover, "visible", False))
        self.doublet_save.on_click(lambda _e: self.s._safe(self.save_doublet_table))
        self.doublet_reset.on_click(lambda _e: self.s._safe(self.reset_doublet_table))
        self.doublet_add.on_click(lambda _e: self.s._safe(self._add_doublet_row))
        self.doublet_apply.on_click(lambda _e: self.s._safe(self.apply_doublet_plan))
        self.doublet_keep.on_click(lambda _e: setattr(self.doublet_ask, "visible", False))
        self.states_btn.on_click(lambda _e: self.s._safe(self.toggle_state_table))
        self.constraints_btn.on_click(lambda _e: self.s._safe(lambda: self.set_constraints_visible(not self.show_constraints)))
        self.state_add.on_click(lambda _e: self.s._safe(self._add_state_row))
        self.state_save.on_click(lambda _e: self.s._safe(self.save_state_table))
        self.state_close.on_click(lambda _e: setattr(self.state_popover, "visible", False))
        self.state_select.param.watch(lambda _e: self.s._safe(self._on_state_select), "value")
        self.suggest_use.on_click(lambda _e: self.s._safe(self.use_suggestion))
        self.split_fix.on_click(lambda _e: self.s._safe(self.fix_splitting))
        self.split_table.on_click(lambda _e: self.s._safe(self.splitting_from_table))
        self.table.on_edit(lambda e: self.s._safe(lambda: self.on_table_edit(e.column, e.row, e.value)))
        self.table.on_click(lambda e: self.s._safe(lambda: self.remove_row(e.row)), column=TRASH_COLUMN)
        for w in (self.fwhm_min, self.fwhm_max):
            w.param.watch(lambda _e: self.s._safe(self._on_limits_edit), "value")
        for w in (self.comp_fwhm_lo, self.comp_fwhm_hi):
            w.param.watch(lambda _e: self.s._safe(self._on_comp_fwhm_edit), "value")
        for w in (self.center_lo, self.center_hi):
            w.param.watch(lambda _e: self.s._safe(self._on_center_bounds_edit), "value")
        self.center_win.param.watch(lambda _e: self.s._safe(self._on_center_window_edit), "value")
        self.models.param.watch(lambda _e: self.s._safe(self._on_model_choice), "value")
        self.table.param.watch(self._on_selection, "selection")
        self.remove_btn.on_click(lambda _e: self.s._safe(self.remove_selected))
        self.center_mode.param.watch(lambda _e: self.s._safe(self._on_center_mode), "value")
        for w in (self.shape, self.fix_fwhm, self.fix_mix, self.fix_area, self.center_ref, self.center_offset,
                  self.fwhm_ref, self.area_ref, self.area_ratio, self.doublet, self.la_alpha, self.la_beta, self.la_m, self.fix_la_alpha,
                  self.fix_la_beta, self.fix_la_m):  # fmt: skip
            w.param.watch(lambda _e: self.s._safe(self._on_details_edit), "value")

    def _after_batch(self) -> None:
        """After "Apply" in the Templates card (round 1122f): redraw step ③ (plot, components table, residual, Status) at once, as Seed
        / Fit do, then tell the Library. Before, only the Library was told, so the region shown kept its old fit until step ③ was left
        and opened again."""
        self.selected = None
        self.s._draw()
        self.s._library_changed()

    def help_panes(self) -> list[Any]:
        """The longer explanations of this step (shown behind ⓘ)."""
        return collect_help(self.panel)

    # ------------------------------------------------------------------------------------------------------------ context

    @property
    def _ctx(self) -> tuple[Any, str, str]:
        store, acq, key = self.s.store, self.s.acquisition, self.s.current_region
        if store is None or acq is None or key is None:
            raise XpsStoreError("No XPS region shown.")
        return store, acq.acq_id, key

    def _template_ctx(self) -> tuple[Any, str, str, str, list[str]]:
        store, aid, key = self._ctx
        return store, aid, key, store.region_line(aid, key), list(self.s.ticked())

    def _shift(self) -> float:
        return float(getattr(self.s, "_fit_shift", 0.0))

    # ------------------------------------------------------------------------------------------------------------ actions

    def _warn_axis(self) -> None:
        store, aid, key = self._ctx
        warn = store.fit_axis(aid, key)[1]
        if warn:
            self.s._notify("warning", warn)

    def ask_detect(self) -> None:
        """Detect peaks; when the region already has components, ask first (they are replaced; names move by position)."""
        store, aid, key = self._ctx
        comps = store.fit_model(aid, key).components
        if not comps:
            self.detect()
            return
        named = sum(1 for c in comps if c.state)
        n = len(comps)
        self._ask_go = self.detect
        self.detect_ask_text.object = (
            "<div style='font-size:12.5px; color:#7c4a03;'>Detect peaks again replaces the "
            f"{n} component{'s' if n != 1 else ''} of this region. "
            + (f"The {named} chemical-state name{'s' if named != 1 else ''} (and names you typed) move to a new component within "
               "0.3 eV of the old one; a name with no new component there is dropped." if named else
               "Names you typed move to a new component within 0.3 eV of the old one.")
            + "</div>"
        )  # fmt: skip
        self.detect_ask.visible = True

    @property
    def window(self) -> float:
        """The ± window (eV) of seeded / copied centres."""
        v = self.seed_window.value
        return float(v) if v is not None and 0 < float(v) <= SEED_WINDOW_MAX_EV else SEED_WINDOW_EV

    def _remember_choice(self) -> None:
        if self._loading or not self.seed_choose.options:
            return
        try:
            _store, aid, key = self._ctx
        except XpsStoreError:
            return
        self._seed_choice[(aid, key)] = list(self.seed_choose.value)

    def _chosen(self) -> list[str] | None:
        """The ticked states (``None`` = no checklist shown: every state of the line)."""
        return list(self.seed_choose.value) if self.seed_choose.options else None

    def ask_seed(self, by_energy: bool = False) -> None:
        """Seed from chemical states. When nothing in the library matches the line, offer the same-element entries in the region's
        range ("Use these by energy?"); when the region already has components, ask first (they are replaced)."""
        store, aid, key = self._ctx
        self.seed_fallback.visible = False
        plan = store.seed_plan(aid, key)
        if not plan["match"].states and not by_energy:
            if not plan["fallback"]:
                raise XpsStoreError(plan["message"])
            lo, hi = plan["range"]
            items = "".join(
                f"<li class='kabal-xps-fit-seed-fallback-row'>{html.escape(r.name)} ({html.escape(r.line)}, {r.be_eV:g} eV)</li>"
                for r in plan["fallback"]
            )
            self.seed_fallback_text.object = (
                f"<div style='font-size:12.5px; color:#7c4a03;'>{html.escape(plan['message'])}<br>Entries of the same element with an "
                f"energy in this region's range ({lo:.1f}–{hi:.1f} eV, calibrated):<ul style='margin:4px 0;'>{items}</ul>"
                "<b>Use these by energy?</b></div>"
            )  # fmt: skip
            self.seed_fallback.visible = True
            return
        n = len(store.fit_model(aid, key).components)
        go = (lambda: self.seed(by_energy=True)) if by_energy else self.seed
        if not n:
            go()
            return
        self._ask_go = go
        self.detect_ask_text.object = (
            "<div style='font-size:12.5px; color:#7c4a03;'>Seed from chemical states replaces the "
            f"{n} component{'s' if n != 1 else ''} of this region with one per library entry of this line.</div>"
        )
        self.detect_ask.visible = True

    def _fill_seed_choice(self) -> None:
        """The checklist of the library states of the region's line (ticked: the user's last choice for this region, else all)."""
        store, aid, key = self._ctx
        plan = store.seed_plan(aid, key)
        match = plan["match"]
        matches = plan.get("matches") or {}
        own = line_base(plan["line"]) if plan["line"] else ""
        if len([m for m in matches.values() if m.states]) > 1:  # round 1122f: several lines: "line · state", grouped by line
            opts = {f"{ln}{SEED_SEP}{n}": (n if ln == own else f"{ln}{SEED_SEP}{n}") for ln, m in matches.items() for n in m.names()}
        else:
            opts = {n: n for m in ([match] + [m for m in matches.values() if m.states and m is not match])[:1] for n in m.names()}
            if not opts:
                opts = {f"{ln}{SEED_SEP}{n}": f"{ln}{SEED_SEP}{n}" for ln, m in matches.items() if m.states for n in m.names()}
        names = list(opts.values())
        groups = {(line_base(r.line), r.name.casefold()): r.group for r in store.list_state_names() if r.group}
        group_of: dict[str, str] = {}
        for label, value in opts.items():
            ln, nm = label.split(SEED_SEP, 1) if SEED_SEP in label else (own, label)
            if (line_base(ln), nm.casefold()) in groups:
                group_of[value] = groups[(line_base(ln), nm.casefold())]
        self._loading = True
        try:
            prev = self._seed_choice.get((aid, key))
            self.seed_choose.own_line = own
            self.seed_choose.group_of = group_of
            self.seed_choose.options = opts
            self.seed_choose.value = [n for n in names if prev is None or n in prev]
        finally:
            self._loading = False
        self.seed_choose_box.visible = bool(names)
        if (aid, key) != self._seed_note_ctx:  # another region: its own library warnings (the seed notes belong to the last seed)
            self._seed_items = [("warn", w) for w in match.warnings]
            self._render_notes()
        self._seed_note_ctx = (aid, key)

    def _render_notes(self) -> None:
        """The Notes card: the seed's notes and library warnings plus the cosmetic fit messages, each once (repeats read ``(×n)``),
        closed by default; the title carries the count (round 1124)."""
        items = [*self._seed_items, *(("warn", t) for t in self._fit_notes)]

        def key(text: str) -> str:
            return " ".join(text.casefold().split()).rstrip(".")

        counts: dict[str, int] = {}
        for _kind, text in items:
            counts[key(text)] = counts.get(key(text), 0) + 1
        rows, seen = [], set()
        for kind, text in items:
            k = key(text)
            if not k or k in seen:
                continue
            seen.add(k)
            more = f" (×{counts[k]})" if counts[k] > 1 else ""
            if kind == "warn":
                rows.append(f"<div class='kabal-xps-fit-seed-warn' style='font-size:12px; color:#b45309;'>⚠ {html.escape(text)}{more}.</div>")
            else:
                rows.append(f"<div style='font-size:12px; color:#475569;'>{html.escape(text)}{more}.</div>")
        self.seed_note.object = "".join(rows)
        self.notes_card.title = f"Notes ({len(rows)})"
        self.notes_card.visible = bool(rows)

    def seed(self, by_energy: bool = False) -> None:
        self.detect_ask.visible = False
        self.seed_fallback.visible = False
        store, aid, key = self._ctx
        out = store.seed_states(aid, key, self.window, chosen=None if by_energy else self._chosen(), by_energy=by_energy)
        res, skipped = out.result, out.skipped
        self._seed_items = [("note", t) for t in out.notes] + [("warn", w) for w in out.warnings]
        self._render_notes()
        self._seed_note_ctx = (aid, key)
        model = store.fit_model(aid, key)
        names = {c.cid: c.name for c in model.components}
        n = len(model.components)
        bits = [f"{n} component{'s' if n != 1 else ''} from the chemical-state library (centres within ± {self.window:g} eV)"]
        if res.ok:
            bits[0] += ", fitted."
            not_sig = [names.get(c, c) for c in res.not_significant]
            if not_sig:
                bits.append(f"Not significant (flagged in the table, kept): {', '.join(not_sig)}.")
        else:
            bits[0] += f"; the fit failed: {res.message}"
        if skipped:
            bits.append("Left out: " + "; ".join(skipped) + ".")
        bits.extend(f"{t}." for t in out.notes)
        bits.extend(f"⚠ {w}." for w in out.warnings)
        self.last_seed_note = " ".join(bits)  # everything said; the toast is the short form (round 1124)
        split = summarize(out.warnings)
        short = bits[:1] + [b for b in bits[1:] if b.startswith(("Not significant", "Left out"))]
        short.extend(f"⚠ {w}." for w in split.problems[:3])
        if len(split.problems) > 3:
            short.append(f"…and {len(split.problems) - 3} more problems (under the table).")
        if split.n_notes + len(out.notes):
            short.append(f"Notes ({split.n_notes + len(out.notes)}) are folded under the table.")
        self.s._notify("success" if res.ok and not skipped and not split.problems else "warning", " ".join(short))
        if res.ok:
            self._warn_axis()
        self.selected = None
        self.s._draw()

    def _on_window_edit(self) -> None:
        """The window changes what the centre check flags (the stored bounds change only when seeded / copied again)."""
        if self.s.store is not None and self.s.current_region is not None and self.model.components:
            self.s._draw()

    def detect(self) -> None:
        self.detect_ask.visible = False
        store, aid, key = self._ctx
        res = store.detect_fit(aid, key, weak=bool(self.weak.value))
        if not res.ok:
            self.s._notify("warning", res.message)
        else:
            self._warn_axis()
            self._weak_hint(res.metrics.get("r2"), res.warnings)
        self.selected = None
        self.s._draw()

    def _weak_hint(self, r2: float | None, warnings: list[str]) -> None:
        """A friendly nudge when a fit explains little or runs into its bounds."""
        at_bound = any("at its bound" in w for w in warnings)
        if (r2 is not None and r2 < 0.9) or at_bound:
            tip = "try Weak signal, or Place peak on each peak you see" if not self.weak.value else "try Place peak on each peak you see"
            self.s._notify("info", f"Weak region (R² {_fmt(r2, 2)}{', values at their bounds' if at_bound else ''}): {tip}.")

    def _on_place_toggle(self) -> None:
        self.place_btn.name = "Click on the plot…" if self.place_btn.value else "Place peak"

    def on_plot_click(self, data: Any) -> None:
        """A click on the plot while "Place peak" is on: a component at the clicked energy (axis shown → stored), fitted."""
        if not self.place_btn.value or not data or self.s.steps.value != STEP_FIT:
            return
        pts = data.get("points") or []
        if not pts or pts[0].get("x") is None:
            return
        self.place_at(float(pts[0]["x"]))

    def place_at(self, shown_eV: float) -> None:
        store, aid, key = self._ctx
        self.place_btn.value = False
        res, name = store.place_peak(aid, key, shown_eV - self._shift())
        if res.ok:
            self.s._notify("success", f"Placed {name} at {shown_eV:.2f} eV and fitted.")
            self._weak_hint(res.metrics.get("r2"), res.warnings)
        else:
            self.s._notify("warning", f"Placed {name} at {shown_eV:.2f} eV; the fit failed: {res.message}")
        self.s._draw()

    def add_component(self) -> None:
        store, aid, key = self._ctx
        e, y, _bg = store.subtracted(aid, key)
        model = store.fit_model(aid, key)
        line = store.region_line(aid, key) or "Peak"
        new = suggest_components(e, y, model, line, store.region_doublet(aid, key), max_new=1, force=True)
        if not new:
            raise XpsStoreError("No signal left to place a component on.")
        model.components.extend(new)
        store.set_fit_model(aid, key, model)
        self.selected = new[0].cid
        self.s._draw()

    def run_fit(self) -> None:
        store, aid, key = self._ctx
        res = store.run_fit(aid, key)
        if not res.ok:
            raise XpsStoreError(res.message)
        self._warn_axis()
        self.s._draw()

    def _on_menu(self, item: str) -> None:
        if item == "clear":
            self.ask_clear()

    def ask_clear(self) -> None:
        """⋯ ▸ Remove all components: a red confirm under the toolbar (round 1122g)."""
        store, aid, key = self._ctx
        n = len(store.fit_model(aid, key).components)
        if not n:
            self.s._notify("info", "This region has no components.")
            return
        self.clear_ask_text.object = (
            f"<div style='font-size:13px; color:#7f1d1d;'>Remove all {n} component{'s' if n != 1 else ''} of this region, with their "
            "fit? Undo brings them back for 5 s.</div>"
        )
        self.clear_ask.visible = True

    def clear(self) -> None:
        store, aid, key = self._ctx
        before = store.fit_snapshot(aid, key)
        n = len(store.fit_model(aid, key).components)
        store.clear_fit(aid, key)
        self.clear_ask.visible = False
        self.selected = None
        self.s._draw()
        if before is not None and n:
            self.undo.show(f"Removed all {n} component{'s' if n != 1 else ''}.", lambda: self._undo_to(aid, key, before))

    def cid_at(self, row: int) -> str | None:
        """The component id of row ``row`` of the table's value (Panel gives events and the selection as positions in ``table.value``,
        whatever the order the user sorted the table in); ``None`` when there is no such row or component."""
        index = self.table.value.index
        if not (0 <= row < len(index)):
            return None
        cid = str(index[row])
        return cid if self.model.by_id(cid) is not None else None

    def row_of(self, cid: str | None) -> int | None:
        """The position of component ``cid`` in the table's value, or ``None``."""
        if cid is None:
            return None
        index = list(self.table.value.index)
        return index.index(cid) if cid in index else None

    def remove_row(self, row: int) -> None:
        """The trash icon of a table row (round 1122g; found by the row's component id since 2026-11-23)."""
        cid = self.cid_at(row)
        if cid is not None:
            self.remove_component(cid)

    def remove_selected(self) -> None:
        if self.selected is not None:
            self.remove_component(self.selected)

    def remove_component(self, cid: str) -> None:
        """Remove one component (links to it become own values, with their current numbers); Undo puts the whole fit back as it was
        (round 1122g)."""
        store, aid, key = self._ctx
        before = store.fit_snapshot(aid, key)
        _entry, name = store.remove_component(aid, key, cid)
        self.selected = None
        self.s._draw()
        self.undo.show(f"Removed “{name}”.", lambda: self._undo_to(aid, key, before))

    def _undo_to(self, aid: str, key: str, snapshot: dict[str, Any] | None) -> None:
        def go() -> None:
            store = self.s.store
            if store is None:
                raise XpsStoreError("No project open.")
            store.restore_fit(aid, key, snapshot)
            self.s._notify("info", "Undone: the components are back.")
            self.s._draw()

        self.s._safe(go)

    def on_table_edit(self, column: str, row: int, value: Any) -> None:
        """A cell edited in the table (row = position in the table's value; the component is found by the row's id, 2026-11-23)."""
        if column not in EDITABLE or self._loading:
            return
        store, aid, key = self._ctx
        model = store.fit_model(aid, key)
        cid = self.cid_at(row)
        comp = model.by_id(cid) if cid is not None else None
        if comp is None:
            return
        field_name = EDITABLE[column]
        if field_name in ("line", "peak_kind"):  # round 1122f
            text = str(value or "").strip()
            if field_name == "line":
                store.set_component_line(aid, key, comp.cid, text or None)
            else:
                if text not in KIND_CHOICES:
                    raise XpsStoreError("Peak type: choose " + ", ".join(KIND_CHOICES) + ".")
                store.set_component_kind(aid, key, comp.cid, KIND_CHOICES[text])
            self.selected = comp.cid
            self.s._draw()
            return
        if field_name == "state":
            text = str(value or "").strip()
            store.set_component_state(aid, key, comp.cid, None if text in ("", NO_STATE) else text)
            self.selected = comp.cid
            self.s._draw()
            return
        if field_name in ("window", "fwhm_min", "fwhm_max", "fix_fwhm", "fwhm_link", "center_link", "center_offset", "area_link",
                          "area_ratio"):
            self._edit_constraint(store, aid, key, model, comp, field_name, value)
            self.selected = comp.cid
            self.s._draw()
            return
        if field_name == "name":
            text = str(value or "").strip()
            if not text:
                raise XpsStoreError("A component needs a name.")
            if any(c.name == text and c.cid != comp.cid for c in model.components):
                raise XpsStoreError(f"Another component is already called '{text}'.")
            comp.name = text
        else:
            v = _num(value)
            if v is None:
                raise XpsStoreError(f"{column}: type a number.")
            if field_name == "center":
                comp.center = v - self._shift()
                if comp.center_min is not None and comp.center_max is not None:  # the bounds follow a centre typed by hand
                    half = (comp.center_max - comp.center_min) / 2.0
                    comp.center_min, comp.center_max = comp.center - half, comp.center + half
            elif field_name == "fwhm":
                if v <= 0:
                    raise XpsStoreError("The FWHM must be positive.")
                comp.fwhm = v
            else:
                if not 0 <= v <= 100:
                    raise XpsStoreError("% Lorentzian runs from 0 to 100.")
                comp.mix = v
        store.set_fit_model(aid, key, model)
        self.selected = comp.cid
        self.s._draw()

    @staticmethod
    def _blank(value: Any) -> bool:
        return value is None or str(value).strip().casefold() in ("", "—", "none", "nan")

    @staticmethod
    def _link_choice(model: FitModel, comp: Any, text: str) -> Any:
        """The component a "→ name" cell names (the text may carry the offset / ratio after the name)."""
        body = text[len(LINK_ARROW):].strip() if text.startswith(LINK_ARROW) else text
        for c in model.components:
            lab = component_label(c)
            if c.cid != comp.cid and (body == lab or body.startswith(lab + " ")):
                return c
        raise XpsStoreError(f"No other component called '{body}'.")

    def _edit_constraint(self, store: Any, aid: str, key: str, model: FitModel, comp: Any, field_name: str, value: Any) -> None:
        """A constraint cell edited (round 1122c): centre window, FWHM bounds, FWHM lock or FWHM link; centre link and ΔBE, area link
        and k (follow-up)."""
        if field_name == "center_link":
            text = str(value or "").strip()
            if text in ("", CENTER_FREE, CENTER_LOCKED):
                store.set_center_link(aid, key, comp.cid, text or CENTER_FREE)
            else:
                store.set_center_link(aid, key, comp.cid, self._link_choice(model, comp, text).cid)
            return
        if field_name == "area_link":
            text = str(value or "").strip()
            if text in ("", LINK_OWN):
                store.set_area_link(aid, key, comp.cid, None)
            else:
                store.set_area_link(aid, key, comp.cid, self._link_choice(model, comp, text).cid)
            return
        if field_name in ("center_offset", "area_ratio"):
            v = _num(value)
            if v is None:
                raise XpsStoreError("Type a number.")
            if field_name == "center_offset":
                store.set_center_offset(aid, key, comp.cid, v)
            else:
                store.set_area_ratio(aid, key, comp.cid, v)
            return
        if field_name == "fix_fwhm":
            comp.fix_fwhm = value if isinstance(value, bool) else str(value).strip().casefold() in ("true", "1", "yes")
            store.set_fit_model(aid, key, model)
            return
        if field_name == "fwhm_link":
            text = str(value or "").strip()
            if text in ("", LINK_OWN):
                store.set_fwhm_link(aid, key, comp.cid, None)
            elif text == LINK_SHARED:
                store.set_fwhm_link(aid, key, comp.cid, "shared")
            else:
                other = next((c for c in model.components if c.name == text), None)
                if other is None:
                    raise XpsStoreError(f"No component called '{text}'.")
                store.set_fwhm_link(aid, key, comp.cid, other.cid)
            return
        v = None if self._blank(value) else _num(value)
        if v is None and not self._blank(value):
            raise XpsStoreError("Type a number of eV, or leave the cell empty.")
        if field_name == "window":
            store.set_center_window(aid, key, comp.cid, v)
        elif field_name == "fwhm_min":
            store.set_fwhm_bounds(aid, key, comp.cid, v, comp.fwhm_max)
        else:
            store.set_fwhm_bounds(aid, key, comp.cid, comp.fwhm_min, v)

    def _on_selection(self, event: Any) -> None:
        if self._loading:
            return
        rows = list(event.new or [])
        cid = self.cid_at(rows[0]) if rows else None
        if cid is not None:
            self.selected = cid
            self._fill_details()

    def _on_center_mode(self) -> None:
        """Centre free | locked | linked (round 1122g): leaving "linked" drops the link (the follows list goes back to own)."""
        if self._loading or self.selected is None:
            return
        if self.center_mode.value != CENTER_LINKED and self.center_ref.value != OWN:
            self._loading = True
            try:
                self.center_ref.value = OWN
            finally:
                self._loading = False
        self._on_details_edit()

    def _on_details_edit(self) -> None:
        if self._loading or self.selected is None:
            return
        try:
            self._apply_details()
        except XpsStoreError:
            self._fill_details()  # the widgets show the stored component again
            raise

    def _apply_details(self) -> None:
        store, aid, key = self._ctx
        model = store.fit_model(aid, key)
        comp = model.by_id(self.selected)
        if comp is None:
            return
        names = {f"{c.name}": c.cid for c in model.components if c.cid != comp.cid}
        mode = self.center_mode.value
        new = replace(
            comp, shape=self.shape.value, fix_center=mode == CENTER_LOCKED, fix_fwhm=self.fix_fwhm.value, fix_mix=self.fix_mix.value,
            fix_area=self.fix_area.value,
        )  # fmt: skip
        if new.shape == "la" and comp.shape == "la":  # the LA values typed (a component just switched to LA keeps its start values)
            # a field still showing the stored value rounded to 3 decimals keeps the stored (fitted) value
            a, b, m = (d if w.value is None or round(d, 3) == float(w.value) else float(w.value) for w, d in
                       ((self.la_alpha, comp.la_alpha), (self.la_beta, comp.la_beta), (self.la_m, comp.la_m)))  # fmt: skip
            if not (LA_EXP_BOUNDS[0] <= a <= LA_EXP_BOUNDS[1] and LA_EXP_BOUNDS[0] <= b <= LA_EXP_BOUNDS[1]):
                raise XpsStoreError(f"LA: α and β run from {LA_EXP_BOUNDS[0]:g} to {LA_EXP_BOUNDS[1]:g} (above 0.5: integrable tails).")
            if not LA_M_BOUNDS[0] <= m <= LA_M_BOUNDS[1]:
                raise XpsStoreError(f"LA: m (the Gaussian FWHM) runs from {LA_M_BOUNDS[0]:g} to {LA_M_BOUNDS[1]:g} eV.")
            new = replace(new, la_alpha=a, la_beta=b, la_m=m, fix_la_alpha=bool(self.fix_la_alpha.value),
                          fix_la_beta=bool(self.fix_la_beta.value), fix_la_m=bool(self.fix_la_m.value))  # fmt: skip
        # links: choosing another component sets the offset / ratio from the current values (editable after); round 1122g: the
        # centre is free | locked | linked (linked with no component chosen yet = the first other component)
        cref = names.get(self.center_ref.value)
        if mode == CENTER_LINKED and cref is None:
            cref = next(iter(names.values()), None)
            if cref is None:
                raise XpsStoreError("Linked: there is no other component to follow.")
        elif mode != CENTER_LINKED and self.center_ref.value == OWN:
            cref = None
        if cref is not None:
            new = replace(new, fix_center=False)
        if cref != comp.center_ref:
            other = model.by_id(cref) if cref else None
            new = replace(new, center_ref=cref, center_offset=round(comp.center - other.center, 3) if other else 0.0)
        elif cref is not None:
            new = replace(new, center_offset=float(self.center_offset.value or 0.0))
        new = replace(new, fwhm_ref=names.get(self.fwhm_ref.value))
        aref = names.get(self.area_ref.value)
        if aref != comp.area_ref:
            other = model.by_id(aref) if aref else None
            ratio = (comp.area / other.area) if (other is not None and other.area > 0) else 1.0
            new = replace(new, area_ref=aref, area_ratio=round(ratio, 4))
        elif aref is not None:
            r = float(self.area_ratio.value or 0.0)
            if r <= 0:
                raise XpsStoreError("The area ratio must be positive.")
            new = replace(new, area_ratio=r)
        if self.doublet.value != comp.doublet:
            ln = component_line(comp, store.region_line(aid, key))  # round 1122f: the component's own line
            d = store.line_doublet(ln) if self.doublet.value else None
            if self.doublet.value and d is None:
                raise XpsStoreError(no_doublet_message(comp.name, ln))  # round 1122g (B e): an s level says so
            new = replace(new.apply_doublet(d), peak_kind="doublet" if self.doublet.value else "singlet")
        model.components = [new if c.cid == comp.cid else c for c in model.components]
        why = validate_model(model)
        if why:
            raise XpsStoreError(why)
        store.set_fit_model(aid, key, model)
        self.s._draw()

    def _on_comp_fwhm_edit(self) -> None:
        """This component's own FWHM bounds typed in the details grid (round 1122g; the same as the table's FWHM min / max)."""
        if self._loading or self.selected is None:
            return
        lo = None if self._blank(self.comp_fwhm_lo.value) else _num(self.comp_fwhm_lo.value)
        hi = None if self._blank(self.comp_fwhm_hi.value) else _num(self.comp_fwhm_hi.value)
        try:
            if (lo is None and not self._blank(self.comp_fwhm_lo.value)) or (hi is None and not self._blank(self.comp_fwhm_hi.value)):
                raise XpsStoreError("FWHM bounds: type a number of eV, or leave the box empty (the project's limit).")
            store, aid, key = self._ctx
            store.set_fwhm_bounds(aid, key, self.selected, lo, hi)
        except XpsStoreError:
            self._fill_details()
            raise
        self.s._draw()

    def _on_center_bounds_edit(self) -> None:
        """Min / Max of a free centre typed in the details grid (round 1124; shown on the plot's axis like the Centre column)."""
        if self._loading or self.selected is None:
            return
        vals = []
        for w in (self.center_lo, self.center_hi):
            v = None if self._blank(w.value) else _num(w.value)
            if v is None and not self._blank(w.value):
                self._fill_details()
                raise XpsStoreError("Centre range: type a number of eV, or leave the box empty (any).")
            vals.append(v)
        shift = self._shift()
        try:
            store, aid, key = self._ctx
            store.set_center_bounds(aid, key, self.selected, *(None if v is None else v - shift for v in vals))
        except XpsStoreError:
            self._fill_details()
            raise
        self.s._draw()

    def _on_center_window_edit(self) -> None:
        """± half-width of a free centre's range typed in the details grid (the table's "± eV")."""
        if self._loading or self.selected is None:
            return
        v = None if self._blank(self.center_win.value) else _num(self.center_win.value)
        try:
            if v is None and not self._blank(self.center_win.value):
                raise XpsStoreError("Centre range: type a number of eV, or leave the box empty (any).")
            store, aid, key = self._ctx
            store.set_center_window(aid, key, self.selected, v)
        except XpsStoreError:
            self._fill_details()
            raise
        self.s._draw()

    def fix_splitting(self) -> None:
        if self.selected is None or self.split_from.value not in self._split_sources:
            raise XpsStoreError("Choose a fit to take the splitting from.")
        store, aid, key = self._ctx
        src = self._split_sources[self.split_from.value]
        store.fix_splitting(aid, key, src["value"], src["source"], None if self.split_all.value else [self.selected])
        self.s._notify("info", f"Splitting fixed at {src['value']:.3f} eV (from {src['source']}): press Fit.")
        self.s._draw()

    def splitting_from_table(self) -> None:
        if self.selected is None:
            return
        store, aid, key = self._ctx
        model = store.fit_model(aid, key)
        comp = model.by_id(self.selected)
        d = store.line_doublet(component_line(comp, store.region_line(aid, key))) if comp is not None else None  # round 1122f
        if d is None:
            raise XpsStoreError("No doublet-table row for this line.")
        model.components = [c.apply_doublet(d) if c.cid == self.selected else c for c in model.components]
        store.set_fit_model(aid, key, model)
        self.s._draw()

    def use_suggestion(self) -> None:
        if self.selected is None or not self._suggested:
            return
        store, aid, key = self._ctx
        store.set_component_state(aid, key, self.selected, self._suggested)
        self.s._draw()

    def _fill_suggestions(self, comp: Any) -> None:
        store, aid, key = self._ctx
        sugg = store.state_suggestions(aid, key, comp.cid)
        self._suggested = sugg[0].name if sugg and sugg[0].name != comp.state else None
        self.suggest_use.visible = self._suggested is not None
        if not sugg:
            self.suggest_text.object = ""
            return
        items = "; ".join(
            f"<b>{html.escape(s.name)}</b> ({s.be_eV:g} eV, {html.escape(s.source)}; Δ {s.delta_eV:+.2f} eV)" for s in sugg[:3]
        )
        self.suggest_text.object = HELP.format(f"Suggested: {items}")

    def _on_state_select(self) -> None:
        if self._loading or self.selected is None:
            return
        store, aid, key = self._ctx
        v = self.state_select.value
        store.set_component_state(aid, key, self.selected, None if v == NO_STATE else v)
        self.s._draw()

    @staticmethod
    def _table_editors(
        names: list[str], components: list[str] | None = None, labels: list[str] | None = None, lines: list[str] | None = None,
    ) -> dict[str, Any]:  # fmt: skip
        eds: dict[str, Any] = {c: None for c in TABLE_COLUMNS if c not in EDITABLE}
        eds["State"] = {"type": "list", "values": ["", *names]}
        eds["Centre link"] = {"type": "list", "values": [CENTER_FREE, CENTER_LOCKED, *(LINK_ARROW + x for x in labels or [])]}
        eds["Area link"] = {"type": "list", "values": [LINK_OWN, *(LINK_ARROW + x for x in labels or [])]}
        eds["FWHM lock"] = {"type": "tickCross"}
        eds["FWHM link"] = {"type": "list", "values": [LINK_OWN, LINK_SHARED, *(components or [])]}
        eds["Peak type"] = {"type": "list", "values": list(KIND_CHOICES)}
        eds["Line"] = {"type": "list", "values": list(lines or [])}
        return eds

    # ------------------------------------------------------------------------------------------------------------ lines (1122f)

    def _fill_lines(self, store: Any, aid: str, key: str) -> None:
        """"Lines in this region": chips for the stored list or the automatic one, "Add line ▾" with the table's other levels in the
        window (round 1122g); the Line column shows when there is more than one line."""
        self.region_line = store.region_line(aid, key)
        self.region_lines = store.region_lines(aid, key)
        typed = store.stored_region_lines(aid, key) is not None
        own = line_base(self.region_line) if self.region_line else ""
        self.lines_editor.set(self.region_lines, own, typed, store.window_line_choices(aid, key))

    def _set_lines(self, lines: list[str] | None) -> None:
        """Store "Lines in this region" (``None`` = automatic). A line that components still sit on cannot be removed."""
        store, aid, key = self._ctx
        if lines is not None:
            keep = {line_base(x) for x in lines}
            on = sorted({line_base(c.line) for c in store.fit_model(aid, key).components if c.line and line_base(c.line) not in keep})
            if on:
                raise XpsStoreError(f"Components sit on {', '.join(on)}: set their Line to another line first.")
        store.set_region_lines(aid, key, lines)
        self.s._draw()

    def _line_hidden(self) -> bool:
        """The Line column is hidden for a one-line region whose components all sit on its line."""
        own = line_base(self.region_line) if self.region_line else ""
        return len(self.region_lines) < 2 and all(not c.line or line_base(c.line) == own for c in self.model.components)

    def _hidden_columns(self) -> list[str]:
        return ([] if self.show_constraints else list(CONSTRAINT_COLUMNS)) + (["Line"] if self._line_hidden() else [])

    # ------------------------------------------------------------------------------------------------------------ state names

    def toggle_state_table(self) -> None:
        if self.state_popover.visible:
            self.state_popover.visible = False
            return
        store, _aid, _key = self._ctx
        self._fill_state_table(store.list_state_names())
        self.state_popover.visible = True

    def _fill_state_table(self, rows: list[StateName]) -> None:
        """The library editor, grouped by line (round 1122g, B c): this region's lines first, in the order of "Lines in this region",
        then the other lines alphabetically, the names without a line last; the order inside a line is kept."""
        order = {line_base(ln): i for i, ln in enumerate(self.region_lines)}

        def rank(r: StateName) -> tuple[int, int, str]:
            b = line_base(r.line) if r.line else ""
            if b in order:
                return (0, order[b], "")
            return (1, 0, b) if b else (2, 0, "")

        ranked = sorted(rows, key=lambda r: (*rank(r), r.group == "", r.group.casefold()))  # stable: the order inside a group is kept
        self.state_table.value = pd.DataFrame(
            [[r.name, r.line, r.group, "" if r.be_eV is None else f"{r.be_eV:g}", r.source, r.note] for r in ranked],
            columns=STATE_COLUMNS, dtype=object,
        )  # fmt: skip

    @staticmethod
    def _state_filter(df: pd.DataFrame, text: str = "") -> pd.DataFrame:
        """The rows of the library editor whose name, line, group or source contains the typed text (case ignored)."""
        t = (text or "").strip().casefold()
        if not t:
            return df
        cols = [c for c in ("Name", "Line", "Group", "Source") if c in df.columns]
        mask = pd.Series(False, index=df.index)
        for c in cols:
            mask |= df[c].astype(str).str.casefold().str.contains(t, regex=False)
        return df[mask]

    def _add_state_row(self) -> None:
        extra = pd.DataFrame([["", "", "", "", "", ""]], columns=STATE_COLUMNS, dtype=object)
        self.state_table.value = pd.concat([self.state_table.value, extra], ignore_index=True)

    def table_states(self) -> list[StateName]:
        """The rows of the library editor (a row with an empty name is dropped)."""

        def text(v: Any) -> str:
            s = "" if v is None else str(v)
            return "" if s.lower() == "nan" else " ".join(s.split())

        out = []
        self.latex_names = []
        for _, r in self.state_table.value.iterrows():
            name, changed = strip_latex(text(r["Name"]))
            name = " ".join(name.split())
            if changed and name:
                self.latex_names.append(f"{text(r['Name'])} → {name}")
            if not name:
                continue
            raw = text(r["BE (eV)"])
            be = _num(raw) if raw else None
            if raw and be is None:
                raise XpsStoreError(f"{name}: type the binding energy as a number of eV.")
            out.append(StateName(name, text(r["Note"]), text(r["Line"]), be, text(r["Source"]), text(r["Group"])))
        return out

    def save_state_table(self) -> None:
        store, _aid, _key = self._ctx
        rows = self.table_states()
        self._fill_state_table(store.save_state_names(rows))
        if self.latex_names:  # once per save: LaTeX is not needed, the app typesets plain names itself
            self.s._notify("warning", "LaTeX removed from the name(s): " + "; ".join(self.latex_names)
                           + ". Type plain text (TiO2, Ti-O); subscripts and charges are typeset for you.")  # fmt: skip
        self.s._notify("success", "Chemical-state names saved for this project.")
        self.s._draw()

    def _on_limits_edit(self) -> None:
        if self._loading:
            return
        store, _aid, _key = self._ctx
        try:
            store.save_fit_limits(FitLimits(float(self.fwhm_min.value or 0.0), float(self.fwhm_max.value or 0.0)))
        except XpsStoreError:
            self._fill_limits(store.fit_limits())  # the inputs show the stored limits again
            raise
        self.s._draw()

    def _on_model_choice(self) -> None:
        if self._loading or self.models.value not in self._model_n:
            return
        store, aid, key = self._ctx
        store.use_candidate(aid, key, self._model_n[self.models.value])
        self.selected = None
        self.s._draw()

    def _fill_models(self, candidates: list[dict[str, Any]], doublet: bool) -> None:
        """One radio option per model "Detect peaks" tried: components, BIC, ΔBIC and why a model was not kept."""
        noun = "doublet" if doublet else "component"
        labels, in_use, info = [], None, []
        self._model_n = {}
        for c in candidates:
            n = int(c.get("n", 0))
            text = f"{n} {noun}{'s' if n != 1 else ''} · BIC {_fmt(c.get('bic'), 1)}"
            if c.get("dbic") is not None:
                text += f" · ΔBIC {c['dbic']:+.1f}"
            if c.get("info_only") or "comparison only" in str(c.get("note") or ""):
                info.append(f"{text} · information only: no peak stands out there (add one with Place peak)")
                continue
            text += " · kept: a peak stands out and the BIC is lower" if c.get("kept") else f" · not kept: {c.get('note') or 'does not lower the BIC'}"
            labels.append(text)
            self._model_n[text] = n
            if c.get("in_use"):
                in_use = text
        self.models_info.object = "".join(
            f"<div style='font-size:12.5px; color:#8a8f98; padding-left:22px;'>{html.escape(s)}</div>" for s in info
        )
        self._loading = True
        try:
            self.models.options = labels
            self.models.value = in_use
        finally:
            self._loading = False
        self.models_box.visible = bool(labels)

    def _fill_limits(self, lim: FitLimits) -> None:
        self._loading = True
        try:
            self.fwhm_min.value, self.fwhm_max.value = lim.fwhm_min, lim.fwhm_max
        finally:
            self._loading = False

    # ------------------------------------------------------------------------------------------------------------ doublet table

    def toggle_doublet_table(self) -> None:
        if self.doublet_popover.visible:
            self.doublet_popover.visible = False
            return
        store, _aid, _key = self._ctx
        self._fill_doublet_table(store.list_line_defaults())
        self.doublet_popover.visible = True

    def _fill_doublet_table(self, rows: list[DoubletDefault]) -> None:
        """The editor rows; an empty value shows as an empty cell, never NaN (a fixed splitting has no bounds, a shared FWHM no
        largest ratio)."""

        def cell(v: float | None) -> str:
            return "" if v is None else f"{v:g}"

        self.doublet_table.value = pd.DataFrame(
            [
                [d.line, cell(d.splitting_eV), cell(d.splitting_min), cell(d.splitting_max), cell(d.ratio), d.fwhm_policy,
                 cell(d.fwhm_ratio_max) if d.fwhm_policy == "separate" else "", d.source]
                for d in rows
            ],
            columns=DOUBLET_COLUMNS, dtype=object,
        )  # fmt: skip

    def _add_doublet_row(self) -> None:
        df = self.doublet_table.value
        extra = pd.DataFrame([["", "", "", "", "0.5", "shared", "", "user"]], columns=DOUBLET_COLUMNS, dtype=object)
        self.doublet_table.value = pd.concat([df, extra], ignore_index=True)

    def table_doublets(self) -> list[DoubletDefault]:
        """The rows of the doublet editor (an empty line name drops the row)."""
        out = []
        for _, r in self.doublet_table.value.iterrows():
            line = str(r["Line"] or "").strip()
            if not line:
                continue
            split = _num(r["Splitting"])
            if split is None:
                raise XpsStoreError(f"{line}: type the splitting in eV.")
            out.append(
                DoubletDefault(
                    line, split, _num(r["Min (eV)"]), _num(r["Max (eV)"]), _num(r["Area ratio"]) or 0.0, str(r["FWHM"] or "shared"),
                    _num(r["Max ×"]) or 2.0, str(r["Source"] or "").strip() or "user",
                )
            )
        return out

    def save_doublet_table(self) -> None:
        store, aid, _key = self._ctx
        old = store.list_line_defaults()
        new = store.save_line_defaults(self.table_doublets())
        self.s._notify("success", "Doublet table saved for this project.")
        plan = store.doublet_update_plan(store.changed_doublet_lines(old, new), aid)
        if plan:  # round 1124: the edit must also reach the doublets that exist: ask
            self._doublet_plan = plan
            n_this, n_all = sum(p["this"] for p in plan), sum(p["all"] for p in plan)
            lines = ", ".join(p["line"] for p in plan)
            self.doublet_ask_text.object = (
                f"<div style='font-size:12.5px; color:#7c4a03;'>Apply to the {n_all} existing doublet{'s' if n_all != 1 else ''} of "
                f"{html.escape(lines)}? Their fits are marked outdated (press Fit again).</div>"
            )
            self.doublet_scope.options = {f"This sample ({n_this})": "this", f"All samples ({n_all})": "all"}
            self.doublet_scope.value = "this" if n_this else "all"
            self.doublet_ask.visible = True
        else:
            self.doublet_ask.visible = False
        self.s._draw()

    def apply_doublet_plan(self) -> None:
        """"Apply" of the question after a doublet-table save: the changed rows reach this sample's / every sample's doublets."""
        store, aid, _key = self._ctx
        plan, self._doublet_plan = self._doublet_plan, []
        n = store.apply_doublet_update([p["line"] for p in plan], aid, self.doublet_scope.value == "all")
        self.doublet_ask.visible = False
        self.selected = None
        self.s._notify("success", f"{n} doublet{'s' if n != 1 else ''} updated; their fits are outdated: press Fit.")
        self.s._draw()
        self.s._library_changed()

    def reset_doublet_table(self) -> None:
        store, _aid, _key = self._ctx
        self._fill_doublet_table(store.reset_line_defaults())
        self.s._notify("info", "Doublet table back to the factory values (design 7.2, from your brief).")
        self.s._draw()

    # ------------------------------------------------------------------------------------------------------------ drawing

    def figure(self, label: str, shift: float, calibrated: bool, note: str | None) -> Any:
        """Load the region's fit, fill the table and the quality line, and return the figure of step ③."""
        store, aid, key = self._ctx
        self.s._fit_shift = shift if calibrated else 0.0
        try:
            e, y, bg = store.subtracted(aid, key)
        except XpsStoreError as exc:
            self.model, self.result, self.stale, self.stale_why = FitModel(), None, False, None
            self._fill_models([], False)
            self._fill_table()
            self.metrics.object = f"<div style='font-size:12.5px; color:#b45309;'>{html.escape(str(exc))}</div>"
            self.diagnose.sync(aid, key, "", False)
            self.warn_line.object = f"<div style='font-size:12.5px; color:#b45309;'>⚠ {html.escape(str(exc))}</div>"
            self.quality_header.object = verdict_header("none", "no background to fit on")
            return message_figure(str(exc))
        self.model, self.result, self.stale_why = store.fit_status(aid, key)
        self.stale = self.stale_why is not None
        self._fill_lines(store, aid, key)
        self._fill_limits(store.fit_limits())
        self._library = store.list_state_names()
        self._state_names = names_by_line(self._library, self.region_lines)
        self._fill_seed_choice()
        self.templates.refresh()
        self.table.editors = self._table_editors(self._state_names, [c.name for c in self.model.components],
                                                 [component_label(c) for c in self.model.components], self.region_lines)  # fmt: skip
        self.table.hidden_columns = self._hidden_columns()
        self._fill_models(store.fit_candidates(aid, key), store.region_doublet(aid, key) is not None)
        self._fill_table()
        self._fill_details()
        self._fill_metrics(bg.text(self._shift()), store.fit_axis(aid, key)[1])  # the range on the axis shown
        self.diagnose.sync(aid, key, self.model.digest(), bool(self.model.components) and self.result is not None and not self.stale)
        comps = [(c.name + (" (2p3/2 + 2p1/2)" if c.doublet else ""), component_curve(c, e)) for c in self.model.components]
        colors = self.component_colors(store)
        self._fill_colors(store)
        links = [self.link_hover(c) for c in self.model.components]
        env = envelope(self.model, e) if self.model.components else None
        stale = self.stale or (self.result is None and bool(self.model.components))
        sigma = store.fit_data(aid, key)[2] if env is not None else None  # the expected noise band of the residual strip
        return build_fit_figure(e, y, comps, env, label, shift, calibrated, note, stale, store.hover_info(aid, e), sigma,
                                component_info=links, component_colors=colors,
                                component_keys=[f"state:{c.state}" if c.state else "" for c in self.model.components])  # fmt: skip

    # ------------------------------------------------------------------------------------------------------------ colours (1122g)

    def component_colors(self, store: Any) -> list[str | None]:
        """The colour of each component: its chemical state's project colour (the same in every sample and in Compare), ``None`` for
        an unnamed component (the plot's own palette)."""
        names = [c.state for c in self.model.components if c.state]
        cmap = store.state_color_map(names) if names else {}
        return [cmap.get(c.state) if c.state else None for c in self.model.components]

    def bind_plot(self, plot: Any) -> None:
        """Called once by the card: the colours box follows the plot's "✎ Edit legend" mode, and a colour picked for a state curve in
        the Style panel is stored as that state's project colour (``StyledPlotly.on_curve_color``)."""
        self._plot = plot
        plot.param.watch(lambda _e: self._on_legend_mode(), "legend_edit")
        plot.on_curve_color = self._style_color

    def _on_legend_mode(self) -> None:
        on = bool(getattr(getattr(self, "_plot", None), "legend_edit", False))
        self.colors_box.visible = on and bool(self._color_pickers)

    def _style_color(self, key: str, colour: str) -> bool:
        """The Style panel's colour of a curve: a state's curve (``state:<name>``) sets that state's project colour."""
        if not key.startswith("state:"):
            return False
        self.s._safe(lambda: self.set_state_color(key[len("state:"):], colour))
        return True

    def set_state_color(self, name: str, colour: str | None) -> None:
        store, _aid, _key = self._ctx
        store.set_state_color(name, colour)
        self.s._draw()

    def _fill_colors(self, store: Any) -> None:
        """One colour swatch per chemical state of this region (shown in "✎ Edit legend" mode)."""
        names = list(dict.fromkeys(c.state for c in self.model.components if c.state))
        cmap = store.state_color_map(names) if names else {}
        if list(self._color_pickers) != names:
            rows: list[Any] = [
                pn.pane.HTML(GROUP_LABEL.format("Colours of the chemical states"), margin=0),
                pn.pane.HTML(HELP.format("One colour per state for the whole project: the same in every sample's fit and in Compare's "
                                         "Chemical states chart."), margin=(0, 0, 8, 0), styles={"max-width": "72ch"}),
            ]  # fmt: skip
            self._color_pickers = {}
            pickers: list[Any] = []
            for n in names:
                cp = pn.widgets.ColorPicker(name=n, value=cmap.get(n, "#0072B2"), width=110, margin=0, css_classes=["kabal-xps-fit-color"])
                cp.param.watch(lambda e, n=n: None if self._loading else self.s._safe(lambda: self.set_state_color(n, e.new)), "value")
                self._color_pickers[n] = cp
                pickers.append(cp)
            reset = pn.widgets.Button(name="Default colours", margin=(8, 0, 0, 0), stylesheets=[QUIET_CSS],
                                      css_classes=["kabal-xps-fit-color-reset"])  # fmt: skip
            reset.on_click(lambda _e: self.s._safe(self.reset_colors))
            rows += [pn.FlexBox(*pickers, margin=0, flex_wrap="wrap", gap="8px 16px"), reset]
            self.colors_box.objects = rows
        else:
            self._loading = True
            try:
                for n, cp in self._color_pickers.items():
                    cp.value = cmap.get(n, cp.value)
            finally:
                self._loading = False
        self._on_legend_mode()

    def reset_colors(self) -> None:
        store, _aid, _key = self._ctx
        for n in self._color_pickers:
            store.set_state_color(n, None)
        self.s._draw()

    def set_constraints_visible(self, show: bool) -> None:
        """Show (▾) or hide (▸) the constraint columns after the nine default ones; editing works in both views (round 1122d)."""
        self.show_constraints = bool(show)
        self.constraints_btn.name = CONSTRAINTS_OPEN if show else CONSTRAINTS_CLOSED
        # collapsed: the nine columns share the card's width (no sideways scroll); expanded: each column at its content's width
        self.table.layout = "fit_data_stretch" if show else "fit_columns"
        self.table.hidden_columns = self._hidden_columns()

    def link_hover(self, c: Any) -> str:
        """The links of one component for its hover (round 1122c follow-up), e.g. "centre → PS4 3- +1.30 eV · FWHM = PS4 3-"."""
        d = describe_links(self.model, c)
        bits = [f"centre {d['centre']}" if "centre" in d else "", f"area {d['area']}" if "area" in d else "",
                f"FWHM {d['fwhm']}" if "fwhm" in d else ""]  # fmt: skip
        return " · ".join(b for b in bits if b)

    def _fill_table(self) -> None:
        sigma = (self.result or {}).get("sigma") or {} if not self.stale else {}
        not_sig = set((self.result or {}).get("not_significant") or []) if not self.stale else set()
        shift = self._shift()
        # round 1122d: checked on the values shown whenever there are components (before, only for a current fit: a fit made outdated
        # by a later change showed values on their bounds as "free")
        at_limit: dict[str, list[str]] = {}
        limits: Any = None
        lo_hi: tuple[float | None, float | None] = (None, None)
        if self.model.components:
            try:
                store, aid, key = self._ctx
                at_limit = store.components_at_limit(aid, key)
                limits = store.fit_limits()
                e = store.subtracted(aid, key)[0]
                if e.size:
                    lo_hi = (float(e.min()), float(e.max()))
            except XpsStoreError:
                at_limit = {}
        anchor = shared_fwhm_anchor(self.model)
        name_of = {c.cid: c.name for c in self.model.components}
        rows = []
        for c in self.model.components:
            s_area = sigma.get(f"{c.cid}.area")
            if s_area is not None and c.doublet:
                s_area *= 1.0 + c.ratio
            links = describe_links(self.model, c)
            status_html = status_cell(self.model, c, shift, limits, *lo_hi, at_limit.get(c.cid, []), c.cid in not_sig, self.region_line)
            window = (round((c.center_max - c.center_min) / 2, 3) if c.center_min is not None and c.center_max is not None
                      and c.center_ref is None and not c.fix_center else "")  # fmt: skip
            link = LINK_SHARED if anchor is not None else (name_of.get(c.fwhm_ref, LINK_OWN) if c.fwhm_ref else LINK_OWN)
            dbl = (
                f"Δ {c.splitting:.2f} eV{' (from another fit)' if c.splitting_source else ''} · {1 / c.ratio:.0f}:1"
                + (f" · FWHM ×{c.fwhm_ratio:.2f}" if c.fwhm_ratio_max > 1 else "")
                if c.doublet and c.ratio > 0
                else "—"
            )
            rows.append([  # COMPACT_COLUMNS, then CONSTRAINT_COLUMNS
                c.name, c.state or "", component_line(c, self.region_line), round(c.center + shift, 3), round(c.fwhm, 3), round(c.mix, 1), f"{c.total_area:.0f}",
                "—" if s_area is None else f"{s_area:.0f}", dbl, status_html,
                links.get("centre", CENTER_FREE), round(c.center_offset, 3) if c.center_ref else "", window,
                "" if c.fwhm_min is None else round(c.fwhm_min, 3), "" if c.fwhm_max is None else round(c.fwhm_max, 3), bool(c.fix_fwhm),
                link, links.get("area", LINK_OWN), round(c.area_ratio, 4) if c.area_ref else "",
                next((k for k, v in KIND_CHOICES.items() if v == c.peak_kind), KIND_AUTO),
            ])  # fmt: skip
        self._loading = True
        try:
            self.table.value = pd.DataFrame(rows, columns=TABLE_COLUMNS, index=pd.Index([c.cid for c in self.model.components], name="cid"))
            if self.selected is None or self.model.by_id(self.selected) is None:
                self.selected = self.model.components[0].cid if self.model.components else None
            idx = self.row_of(self.selected)
            self.table.selection = [] if idx is None else [idx]
        finally:
            self._loading = False

    def _fill_details(self) -> None:
        comp = self.model.by_id(self.selected) if self.selected else None
        self.details.visible = comp is not None
        if comp is None:
            return
        others = [OWN] + [c.name for c in self.model.components if c.cid != comp.cid]
        name_of = {c.cid: c.name for c in self.model.components}
        self._loading = True
        try:
            line = component_line(comp, self.region_line) if self.region_line else ""
            self.detail_title.object = (
                f"<div style='font-size:14px; font-weight:700; color:#1f3a5f;'>{html.escape(comp.name)}"
                f"<span style='font-weight:400; color:#5b5e64;'>{(' · ' + html.escape(line)) if line else ''} · details</span></div>"
            )
            names = list(self._state_names)
            if comp.state and comp.state not in names:
                names.append(comp.state)
            self.state_select.options = [NO_STATE, *names]
            self.state_select.value = comp.state or NO_STATE
            self._fill_suggestions(comp)
            self.shape.value = comp.shape
            self.la_row.visible = comp.shape == "la"
            self.la_alpha.value, self.la_beta.value, self.la_m.value = (round(v, 3) for v in (comp.la_alpha, comp.la_beta, comp.la_m))
            self.fix_la_alpha.value, self.fix_la_beta.value, self.fix_la_m.value = comp.fix_la_alpha, comp.fix_la_beta, comp.fix_la_m
            self.fix_fwhm.value = comp.fix_fwhm
            self.fix_mix.value, self.fix_area.value = comp.fix_mix, comp.fix_area
            self.center_mode.value = CENTER_LINKED if comp.center_ref else (CENTER_LOCKED if comp.fix_center else CENTER_FREE)
            self.center_link_row.visible = comp.center_ref is not None
            self.center_range_row.visible = comp.center_ref is None and not comp.fix_center  # only a free centre has a range
            shift = self._shift()
            self.center_lo.value = "" if comp.center_min is None else f"{comp.center_min + shift:.3f}".rstrip("0").rstrip(".")
            self.center_hi.value = "" if comp.center_max is None else f"{comp.center_max + shift:.3f}".rstrip("0").rstrip(".")
            self.center_win.value = ("" if comp.center_min is None or comp.center_max is None
                                     else f"{(comp.center_max - comp.center_min) / 2:.3f}".rstrip("0").rstrip("."))  # fmt: skip
            lim = self._limits()
            self.comp_fwhm_lo.placeholder = f"project {lim.fwhm_min:g}" if lim else ""
            self.comp_fwhm_hi.placeholder = f"project {lim.fwhm_max:g}" if lim else ""
            self.comp_fwhm_lo.value = "" if comp.fwhm_min is None else f"{comp.fwhm_min:g}"
            self.comp_fwhm_hi.value = "" if comp.fwhm_max is None else f"{comp.fwhm_max:g}"
            for w in (self.center_ref, self.fwhm_ref, self.area_ref):
                w.options = others
            self.center_ref.value = name_of.get(comp.center_ref or "", OWN)
            self.center_offset.value = comp.center_offset
            self.center_offset.disabled = comp.center_ref is None
            self.fwhm_ref.value = name_of.get(comp.fwhm_ref or "", OWN)
            self.area_ref.value = name_of.get(comp.area_ref or "", OWN)
            self.area_ratio.value = comp.area_ratio
            self.area_ratio.disabled = comp.area_ref is None
            self.doublet.value = comp.doublet
            if comp.doublet:
                bounds = (
                    "fixed" if comp.splitting_min is None or comp.splitting_max is None
                    else f"fitted in {comp.splitting_min:g}–{comp.splitting_max:g} eV"
                )  # fmt: skip
                if comp.splitting_source:
                    bounds = f"fixed from {html.escape(comp.splitting_source)}"
                fw = "same FWHM" if comp.fwhm_ratio_max <= 1 else f"2p1/2 FWHM up to ×{comp.fwhm_ratio_max:g}"
                self.doublet_info.object = HELP.format(
                    f"Splitting {comp.splitting:.3f} eV ({bounds}) · area ratio {comp.ratio:g} · {fw}"
                )
                store, aid, key = self._ctx
                srcs = store.splitting_sources(aid, key)
                self._split_sources = {s["label"]: s for s in srcs}
                self.split_from.options = list(self._split_sources)
                self.split_row.visible = bool(srcs) or bool(comp.splitting_source)
                self.split_table.visible = bool(comp.splitting_source)
            else:
                self.doublet_info.object = ""
                self.split_row.visible = False
        finally:
            self._loading = False

    def _limits(self) -> FitLimits | None:
        try:
            return self._ctx[0].fit_limits()
        except XpsStoreError:
            return None

    def _fill_metrics(self, bg_message: str, axis_warning: str | None = None) -> None:
        """The Fit quality card (round 1122g): a one-line traffic light in its header, the statistics inside; the warnings stay
        visible as amber lines under it (``warn_line``)."""
        warns = self._fill_metrics_body(bg_message)
        extra: list[tuple[str, str]] = [("kabal-xps-fit-axis", axis_warning)] if axis_warning else []
        try:  # 2026-11-21 (third round): a named component far from its library energy; round 1122g: a state on the wrong line
            store, aid, key = self._ctx
            far = store.centre_warnings(aid, key, self.window) if self.model.components else []
            wrong = store.line_warnings(aid, key) if self.model.components else []
        except Exception:  # the checks are never worth breaking the step; logged
            logger.exception("XPS: the centre / line check could not run")
            far, wrong = [], []
        extra += [("kabal-xps-fit-far", w) for w in far] + [("kabal-xps-fit-line-warn", w) for w in wrong]
        all_rows = [*extra, *(("kabal-xps-fit-warn", w) for w in warns)]
        # round 1124: problems stay in view, once each; cosmetic notes are folded into "Notes (n)"
        rows = [(c, w) for c, w in all_rows if not is_note(w)]
        merged = dedupe([w for _c, w in rows])
        self._fit_notes = [w for _c, w in all_rows if is_note(w)]
        self._render_notes()
        self.warn_line.object = "".join(
            f"<div class='kabal-xps-fit-warn' style='font-size:12.5px; line-height:1.4; color:#b45309; max-width:110ch;'>⚠ {html.escape(w)}</div>"
            for w in merged
        )  # fmt: skip
        level, line = fit_verdict(self.result, self.stale, len(self.model.components), merged)
        self.quality_header.object = verdict_header(level, line)

    def _fill_metrics_body(self, bg_message: str) -> list[str]:
        """The statistics inside the Fit quality card; returns the fit's warnings (shown under the card)."""
        if not self.model.components:
            self.metrics.object = HELP.format(
                "No components yet: press <b>Detect peaks</b> or <b>Seed from chemical states</b> to start. The fit uses the data minus "
                f"the background of step ② ({html.escape(bg_message)})"
            )
            return []
        if self.result is None or self.stale:
            why = f" ({html.escape(self.stale_why)})" if self.stale_why else ""
            self.metrics.object = (
                f"<div style='font-size:12.5px; color:#b45309;'>Not fitted since the last change{why}: press <b>Fit</b>. "
                "The curves show the current values.</div>"
            )
            return []
        m = self.result.get("metrics") or {}
        r2, rms, noise, ab, b = m.get("r2"), m.get("rms"), m.get("noise"), m.get("abbe"), m.get("bic")
        n_free, n_pts = int(m.get("n_free", 0)), int(m.get("n_points", 0))
        weighted = bool(m.get("weighted"))
        weights = (
            f"weighted for counting noise (σ ∝ √intensity, scaled to the measured noise) · χ²/dof {_fmt(m.get('chi2_red'), 2)} "
            "(≈ 1: residuals at the noise level)" if weighted else "unweighted"
        )  # fmt: skip
        text = (
            f"R² {_fmt(r2, 4)} · residual RMS {_fmt(rms, 0)} c/s (noise ≈ {_fmt(noise, 0)} c/s) · Abbe {_fmt(ab, 2)} "
            f"(≈ 1: random residuals; towards 0: structure left) · BIC {_fmt(b, 1)} · {n_free} free values on {n_pts} points · "
            f"{weights}"
        )
        warns = list(self.result.get("warnings") or [])
        store = self._ctx[0]
        for w in close_components(self.model, store.fit_limits().fwhm_min):  # also for fits stored before this check existed
            if w not in warns:
                warns.append(w)
        self.metrics.object = (
            f"<div style='font-size:12.5px; line-height:1.45; color:#3f4247; max-width:110ch;'>{html.escape(text)}"
            f"<div style='color:#64748b;'>On the data minus the background: {html.escape(bg_message)}</div></div>"
        )
        return warns


__all__ = ["COMPACT_COLUMNS", "CONSTRAINT_COLUMNS", "CONTROL_HELP", "TABLE_COLUMNS", "FitStep", "status_cell", "status_parts"]
