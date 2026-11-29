"""Single-scan XRD view (Phase 11.6): scan properties, processing and the tabs Pattern | Baseline | Peaks | Phases.

All numbers and figures come from ``ui/xrd_render`` (shared with the dashboard panels); this module owns the widgets and the state
of the open scan. Processing parameters are stored with the scan as soon as they change (the stored points are never touched).
"""

from __future__ import annotations

import html
import io
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, ClassVar

import numpy as np
import panel as pn

from kabal.core.linking import format_base_experiment_label
from kabal.core.xrd import peaks as pk
from kabal.core.xrd import phases as ph
from kabal.core.xrd.cif import temperature_note
from kabal.core.xrd.evolution import state_of
from kabal.core.xrd.model import (
    BACKGROUND_TYPE,
    GEOMETRIES,
    RADIATIONS,
    SCAN_TYPE_LABELS,
    SCAN_TYPES,
    Wavelength,
)
from kabal.core.xrd.path import format_potential
from kabal.core.xrd.processing import ProcessingParams
from kabal.core.xrd.versions import ACTIVE, PatternVersion
from kabal.storage.xrd import XrdScan, XrdStoreError
from kabal.storage.xrd_service import XrdService, cif_temperature
from kabal.ui import debounce
from kabal.ui import xrd_plots as xp
from kabal.ui import xrd_render as xr
from kabal.ui import xrd_widgets as xw
from kabal.ui.add_to_dashboard import DashboardHooks, StarButton
from kabal.ui.app_style import StyledPlotly
from kabal.ui.axis_range_controls import AxisRangeControls
from kabal.ui.style import (
    GRID,
    ICON_BUTTON_CSS,
    SEGMENTED_CSS,
    STATUS_SELECT_CSS,
    TOOLBAR_BUTTON_CSS,
    TOOLBAR_CHECK_CSS,
    TOOLBAR_FIELD_CSS,
    css_tooltip,
)
from kabal.ui.xrd_identify import IdentifyControls
from kabal.ui.xrd_widgets import (
    AXIS_OPTIONS,
    ProcessingControls,
    ScanStateChips,
    TabBar,
    WindowNavigator,
    processing_parts,
    recipe_html,
    section_card,
    set_section_title,
)

logger = logging.getLogger(__name__)
#: a value read from the file name and not confirmed (or a state not known): the app's amber
AMBER_FIELD_CSS = ":host input, :host select { background-color: #fef3c7 !important; border-color: #f59e0b !important; }"

PLOT_HEIGHT = 560
RADIATION_OPTIONS = {**{f"{n} Kα": n for n in RADIATIONS}, "Custom…": "custom", "Unknown": "unknown"}
FIT_MODES = {"Joint (overlapping peaks together)": "window", "Each peak alone": "peak"}
MATCH_MODES = {"Δ2θ (°)": "2theta", "Δd (Å)": "d"}
PATTERN_VIEWS = {"Raw": "raw", "Processed": "processed", "Both": "both"}
DATA_CHOICES = {"Processed": "processed", "Raw": "raw"}
PH_LIST_HEIGHT = 290  # about ten rows of the reference list


@dataclass
class XrdContext:
    """What the XRD views need from the app."""

    get_service: Callable[[], XrdService | None]
    get_hooks: Callable[[], DashboardHooks | None]
    notify: Callable[[str, str], None]  # (level: info | warning | error | success, message)
    library_changed: Callable[[], None]
    scan_deleted: Callable[[str], None] = lambda _sid: None
    #: the reference library changed (a CIF was added or removed): every view that lists it reloads
    references_changed: Callable[[], None] = lambda: None


def plot_pane(height: int = PLOT_HEIGHT, kind: str = "", label: str = "") -> pn.pane.Plotly:
    """A plot of the XRD workspace; ``kind`` lists it in the Style panel (curve colours) and keys its axis ranges (Phase 8d review round)."""
    return StyledPlotly(
        None, style_group="experiment" if kind else "", style_kind=kind, style_label=label,
        sizing_mode="stretch_width", height=height, margin=0, config={"responsive": True, "displaylogo": False, "scrollZoom": False},
        css_classes=["kabal-xrd-plot"],
    )  # fmt: skip


def notes_html(notes: list[str]) -> str:
    if not notes:
        return ""
    items = "".join(f"<li>{html.escape(n)}</li>" for n in notes[:8])
    return f"<ul style='margin:4px 0 0 18px; padding:0; color:#9a3412; font-size:12px;'>{items}</ul>"


def section_title(text: str) -> pn.pane.HTML:
    return pn.pane.HTML(
        f"<div style='font-weight:600; color:#1f3a5f; font-size:13px; margin-top:6px;'>{html.escape(text)}</div>",
        margin=(6, 6, 0, 6),
    )


_CHIP = "display:inline-block; font-size:12px; line-height:20px; padding:0 8px; border-radius:10px; margin:0 6px 4px 0; white-space:nowrap;"
_CHIP_PLAIN = f"{_CHIP} background:#edf1f6; color:#1f3a5f;"
_CHIP_AMBER = f"{_CHIP} background:#fef3c7; color:#7c4a03;"


def scan_chips(
    scan: XrdScan, potential_v: float | None, batch_state: str = "manual", include_state: bool = True
) -> list[tuple[str, str, str]]:
    """``(css class, tooltip, text)`` of the chips under the title: type · batch · composition · radiation · date · potential · state.

    A chip is amber while its value was only read from the file name and not confirmed yet, or when the state is unknown.
    ``include_state=False`` leaves out the state (the scan view draws state and cycle as clickable chips, :class:`ScanStateChips`)."""
    from kabal.core.xrd.evolution import STATE_LABELS, state_of

    flags = scan.meta.get("filename_tokens") or {}

    def pending(key: str) -> bool:
        f = flags.get(key)
        return isinstance(f, dict) and not f.get("confirmed", True)

    wl = scan.wavelength
    chips: list[tuple[str, str, str]] = [("plain", "Scan type", SCAN_TYPE_LABELS.get(scan.scan_type, scan.scan_type).lower())]
    chips.append(
        ("amber" if batch_state == "filename" else "plain",
         "Batch read from the file name: not confirmed yet" if batch_state == "filename" else "Batch", scan.batch or "no batch")
    )  # fmt: skip
    if scan.sample_name:
        chips.append(("amber" if pending("cell") else "plain", "Cell", scan.sample_name))
    if scan.composition:
        chips.append(
            ("amber" if pending("composition") else "plain",
             "Composition read from the file name: not confirmed yet" if pending("composition") else "Composition", scan.composition)
        )  # fmt: skip
    chips.append(
        ("plain", f"Radiation, source of the wavelength: {wl.source}", f"{wl.radiation} Kα1 {wl.ka1:.6f} Å")
        if wl.known and wl.ka1 is not None else ("red", "No wavelength: only the 2θ axis is available", "wavelength unknown")
    )
    when = scan.acquired_at.split("T")[0].split(" ")[0] if scan.acquired_at else ""
    if not when and isinstance(flags.get("date"), dict):
        when = str(flags["date"].get("value") or "")
    if when:
        chips.append(("plain", "Acquired" if scan.acquired_at else "Date read from the file name", when))
    if potential_v is not None:
        amber = scan.potential_source == "filename"
        chips.append(
            ("amber" if amber else "plain", "Potential read from the file name: not confirmed yet" if amber else "Potential", f"{format_potential(potential_v)} V")
        )  # fmt: skip
    if not include_state:
        return chips
    state = state_of(scan.meta)
    cycle = f" · cycle {scan.cycle}" if scan.cycle > 1 else ""
    chips.append(
        (
            "amber" if state == "unknown" or pending("state") else "plain",
            "State not given in the file name: choose it in Scan properties" if state == "unknown"
            else ("State read from the file name: not confirmed yet" if pending("state") else "State of the sample"),
            STATE_LABELS[state] + cycle,
        )
    )  # fmt: skip
    return chips


def scan_chips_html(scan: XrdScan, potential_v: float | None, batch_state: str = "manual", include_state: bool = True) -> str:
    """The chips as inline HTML spans."""
    style = {"plain": _CHIP_PLAIN, "amber": _CHIP_AMBER, "red": f"{_CHIP} background:#fef2f2; color:#991b1b;"}
    return "".join(
        f"<span class='kabal-xrd-chip kabal-xrd-chip-{kind}{' kabal-badge-amber' if kind == 'amber' else ''}' title='{html.escape(tip, quote=True)}' style='{style[kind]}'>{html.escape(text)}</span>"
        for kind, tip, text in scan_chips(scan, potential_v, batch_state, include_state)
    )  # fmt: skip


def scan_title_html(scan: XrdScan, potential_note: str) -> str:
    """The title: scan name and its small id."""
    return (
        f"<div class='kabal-xrd-header' title='{html.escape(potential_note, quote=True)}'><span style='font-size:18px; font-weight:600; color:#1c1d1f;'>"
        f"{html.escape(scan.name)}</span> <span style='color:#6b6e74; font-size:12px;'>{html.escape(scan.scan_id)}</span></div>"
    )  # fmt: skip


def scan_header_html(scan: XrdScan, potential_note: str, potential_v: float | None, batch_state: str = "manual") -> str:
    """The title (scan name, small id) and the chips line under it, all as HTML (state included as a plain chip)."""
    chips = scan_chips_html(scan, potential_v, batch_state)
    return scan_title_html(scan, potential_note).removesuffix("</div>") + f"<div class='kabal-xrd-chips' style='margin-top:6px;'>{chips}</div></div>"


def no_wavelength_html() -> str:
    return (
        "<div class='kabal-xrd-nowl' style='background:#fef2f2; border:1px solid #fecaca; color:#991b1b; padding:8px 12px; border-radius:6px; "
        "font-size:13px;'><b>No X-ray wavelength for this scan.</b> Only the 2θ axis is available; the d and Q axes, Kα2 removal, "
        "Scherrer sizes and phase matching are disabled. Choose the radiation below (Scan properties).</div>"
    )


def peak_table_html(fits: list[pk.PeakFit], wl: Wavelength, scherrer: tuple[float, float] | None) -> str:
    """HTML table of the fitted reflections. ``scherrer`` = (K, instrumental FWHM) when both are given by the user."""
    if not fits:
        return "<div style='color:#64748b; font-size:13px;'>No reflections found with these settings.</div>"
    head = ["#", "2θ (°)", "d (Å)", "FWHM (°)", "η", "Area (counts·°)", "Height", "Flags"]
    if scherrer is not None:
        head.insert(4, "Size τ (Å) — approximate")
    rows = []
    for i, f in enumerate(fits, start=1):
        d = (
            float(wl.ka1 / (2.0 * np.sin(np.radians(f.position) / 2.0)))
            if wl.known and np.isfinite(f.position)
            else None
        )  # type: ignore[operator]
        size = ""
        if scherrer is not None:
            try:
                r = pk.scherrer(f.fwhm, f.position, wl, scherrer[0], scherrer[1])
                size = f"{r.size_A:.0f}" if r.size_A is not None else "not broader than instrument"
            except ValueError as exc:
                size = html.escape(str(exc))
        cells = [
            str(i), _pm(f.position, f.position_err, 3), f"{d:.4f}" if d is not None else "—", _pm(f.fwhm, f.fwhm_err, 3),
            _pm(f.eta, f.eta_err, 2), _pm(f.area, f.area_err, 1), f"{f.height:.4g}" if np.isfinite(f.height) else "—", html.escape(", ".join(f.flags)),
        ]  # fmt: skip
        if scherrer is not None:
            cells.insert(4, size)
        grey = " color:#94a3b8;" if "low_significance" in f.flags else ""
        rows.append(
            "<tr>" + "".join(f"<td style='padding:3px 8px; text-align:right;{grey}'>{c}</td>" for c in cells) + "</tr>"
        )
    th = "".join(
        f"<th style='padding:3px 8px; text-align:right; border-bottom:1px solid #cbd5e1;'>{h}</th>" for h in head
    )
    return (
        "<table class='kabal-xrd-peak-table' style='border-collapse:collapse; font-size:12.5px;'>"
        f"<thead><tr>{th}</tr></thead><tbody>{''.join(rows)}</tbody></table>"
    )


def _pm(v: float, e: float, nd: int) -> str:
    if not np.isfinite(v):
        return "—"
    return f"{v:.{nd}f} ± {e:.{nd}f}" if np.isfinite(e) else f"{v:.{nd}f}"


ACTIVE_LABEL = "Active processing"


class XrdScanView:
    """The open scan: header, properties and the four tabs Pattern | Processing | Peaks | Phases."""

    TABS: ClassVar[list[str]] = ["Pattern", "Processing", "Peaks", "Phases"]

    def __init__(self, ctx: XrdContext) -> None:
        self.ctx = ctx
        self.scan_id: str | None = None
        self.scan: XrdScan | None = None
        self.processing = ProcessingParams()
        self.axis = "2theta"
        self.fits: list[pk.PeakFit] = []
        self._matched: set[str] = set()  # names of the reference phases that matched the scan (marked in the list)
        #: False while a dashboard panel is edited: the processing then lives in the panel's spec and never touches the scan
        self.persist_processing = True
        self._loading = False
        self._relayout_seen: dict[str, Any] = {}
        self._build()

    # ------------------------------------------------------------------------------------------------------------ build

    def _build(self) -> None:
        self.header = pn.pane.HTML("", margin=(0, 0, 4, 0), sizing_mode="stretch_width")
        #: the metadata line: the read-only chips, then the state and cycle chips that open a menu (the only place they are edited)
        self.chips_pane = pn.pane.HTML(
            "", margin=0, css_classes=["kabal-xrd-chips"], styles={"flex": "0 1 auto", "width": "fit-content", "max-width": "100%"},
        )  # fmt: skip
        self.state_chips = ScanStateChips(self._state_picked, self._cycle_picked)
        self.chips_row = pn.FlexBox(
            self.chips_pane, *self.state_chips.objects, margin=(GRID - 2, 0, 0, 0), align_items="center", flex_wrap="wrap",
            css_classes=["kabal-xrd-chips-row"],
        )  # fmt: skip
        self.header_box = pn.Column(self.header, self.chips_row, margin=0, sizing_mode="stretch_width")
        self.nowl = pn.pane.HTML(no_wavelength_html(), visible=False, margin=(0, 0, 6, 0), sizing_mode="stretch_width")
        self.set_cu = pn.widgets.Button(
            name="Set Cu Kα", width=100, visible=False, margin=(0, 4), css_classes=["kabal-xrd-set-cu"]
        )
        self.set_mo = pn.widgets.Button(
            name="Set Mo Kα", width=100, visible=False, margin=(0, 4), css_classes=["kabal-xrd-set-mo"]
        )
        self.set_cu.on_click(lambda _e: self._quick_radiation("Cu"))
        self.set_mo.on_click(lambda _e: self._quick_radiation("Mo"))

        # numeric inputs recompute ~400 ms after the last change, with a small "updating…" badge near the plot
        self.updating = debounce.UpdatingBadge()
        self._render_deb = debounce.Debouncer(self._render_active, self.updating)

        # shared toolbar
        self.axis_sel = pn.widgets.Select(
            name="x axis",
            options=AXIS_OPTIONS,
            value="2theta",
            width=84,
            height=32,
            margin=0,
            css_classes=["kabal-xrd-axis"],
            stylesheets=[TOOLBAR_FIELD_CSS],  # also hides the widget label: the group label "View" names it
        )
        self.axis_sel.description = "x axis: 2θ, or d / Q when the wavelength is known"
        self.log_y = pn.widgets.Checkbox(name="log y", value=False, height=32, margin=0, css_classes=["kabal-xrd-logy"], stylesheets=[TOOLBAR_CHECK_CSS])
        self.grid = pn.widgets.Checkbox(name="grid", value=False, height=32, margin=0, css_classes=["kabal-xrd-grid"], stylesheets=[TOOLBAR_CHECK_CSS])
        self.navigator = WindowNavigator(self._on_window_changed)
        #: an icon button in the title row, next to the star (the tooltip names it; the peak table is exported from the Peaks tab)
        self.export_pattern = pn.widgets.FileDownload(
            callback=self._pattern_csv, filename="xrd_pattern.csv", label="⬇", button_type="default", width=32, height=32,
            margin=0, css_classes=["kabal-xrd-export-pattern", "kabal-icon-btn"], stylesheets=[TOOLBAR_BUTTON_CSS, ICON_BUTTON_CSS, css_tooltip("Export CSV")],
        )  # fmt: skip
        self.export_pattern.description = "Export CSV"
        self.star = StarButton(self._star_spec, self.ctx.get_hooks)
        for w in (self.axis_sel, self.log_y, self.grid):
            w.param.watch(self._display_changed, "value")
        #: the processing behind "Processed", always visible in the muted status line: "· SNIP 60 it. · Kα2 off · smoothing 11/3"
        self.active_line = pn.pane.HTML(
            "", margin=0, sizing_mode="stretch_width", css_classes=["kabal-xrd-active-processing"], styles={"min-width": "0"}
        )
        #: which processed pattern Pattern / Peaks / Phases (and the ☆) use as "Processed": the active processing or a saved version
        self.version_id: str = ACTIVE
        self.version_sel = pn.widgets.Select(
            name="Processed pattern",
            options={ACTIVE_LABEL: ACTIVE},
            value=ACTIVE,
            width=170,
            height=24,
            margin=0,
            css_classes=["kabal-xrd-version-select"],
            stylesheets=[STATUS_SELECT_CSS],  # small and muted, label hidden: "Version:" in front of it names it
        )
        self.version_sel.description = "Processed pattern: the active processing or a saved version (used by Pattern, Peaks, Phases and the dashboard)"
        self.version_sel.param.watch(self._version_changed, "value")
        #: the muted status line under the toolbar: "Version: [Active processing ▾] · no baseline · Kα2 off · smoothing 11/3"
        self.status_row = pn.Row(
            pn.pane.HTML("<span style='font-size:12px; color:#5b5e64; line-height:24px;'>Version:</span>", margin=0, css_classes=["kabal-xrd-version-label"]),
            self.version_sel, self.active_line, self.updating.pane,
            sizing_mode="stretch_width", margin=(GRID, 0, 0, 0), css_classes=["kabal-xrd-status-line"],
            styles={"align-items": "center", "gap": "6px", "flex-wrap": "nowrap", "min-height": "24px"},
        )  # fmt: skip
        self.version_row = self.status_row  # kept as the name of the line under the toolbar (older callers)

        #: one ☆ on the head of every plot (Pattern, Peaks, Phases), next to the one of the panel's chrome: all capture the visible tab
        self._plot_stars: list[StarButton] = []
        # processing
        self.proc = ProcessingControls(
            self._processing_changed, badge=self.updating, on_background_file=self._add_background_file,
            on_error=lambda msg: self.ctx.notify("warning", msg),
        )  # fmt: skip
        # properties
        self._build_properties()
        # tabs
        self._build_pattern_tab()
        self._build_processing_tab()
        self._build_peaks_tab()
        self.prominence, self.min_dist = (
            self.pk_prom,
            self.pk_dist,
        )  # detection settings live in Peaks only; "Mark peaks" uses them
        self._build_phases_tab()
        self.tabs = TabBar(
            [("Pattern", self.pattern_tab), ("Processing", self.processing_tab), ("Peaks", self.peaks_tab), ("Phases", self.phases_tab)]
        )
        self.tabs.param.watch(self._tab_changed, "active")
        self._build_toolbar()

        self.props_card = pn.Card(
            self.props_box,
            title="Scan properties",
            collapsed=True,
            margin=(0, 0, 6, 0),
            sizing_mode="stretch_width",
            css_classes=["kabal-xrd-props-card"],
        )
        # shown only while a dashboard panel is edited: the processing of the panel is the panel's, not the scan's
        self.default_note = pn.pane.HTML(
            "<div style='font-size:12px; color:#1e40af;'>Editing a dashboard panel: the processing belongs to the panel only. "
            "Use the button to make it the default processing of the scan.</div>",
            margin=(2, 6), css_classes=["kabal-xrd-default-note"],
        )  # fmt: skip
        self.set_default_btn = pn.widgets.Button(
            name="Set as scan default", margin=(2, 6), css_classes=["kabal-xrd-set-default"]
        )
        self.set_default_btn.on_click(lambda _e: self._set_scan_default())
        self.options_card = pn.Card(
            self.default_note, self.set_default_btn, title="Panel settings", collapsed=False, visible=False, margin=(0, 0, 6, 0),
            sizing_mode="stretch_width", css_classes=["kabal-xrd-proc-card", "kabal-xrd-options-card"],
        )  # fmt: skip
        # Phase 8d review round: the axis ranges of the plot of the active tab (kept with that plot's look, stored when it is starred)
        self.ranges = AxisRangeControls(self._active_plot)
        self.plot_options_card = pn.Card(
            self.ranges.box, title="Plot options", collapsed=True, margin=(0, 0, 6, 0), sizing_mode="stretch_width",
            css_classes=["kabal-xrd-plot-options-card"],
        )  # fmt: skip
        self.side_cards = [self.options_card, self.plot_options_card, self.props_card]
        side = pn.Column(*self.side_cards, width=350, margin=(0, 12, 0, 0))
        #: title and chips on the left, the dashboard star on the right; then the prominent tab bar, ONE grouped toolbar, the muted active line, the plot
        # the title and its metadata line take all the width left of the star (the chips need it to stay on one line)
        self.header_box.styles = {"flex": "1 1 auto", "min-width": "0"}
        #: the card header's actions, on one centre line: ⬇ (Export CSV) next to the ☆
        self.title_actions = pn.Row(
            self.export_pattern, self.star.widget, self.star.with_export(self._active_plot, "XRD pattern"), margin=0,
            css_classes=["kabal-xrd-title-actions"],
            styles={"align-items": "center", "gap": f"{GRID}px", "flex-wrap": "nowrap", "flex": "0 0 auto"},
        )  # fmt: skip
        self.title_row = pn.Row(
            self.header_box, self.title_actions,
            sizing_mode="stretch_width", margin=(0, 0, GRID, 0), css_classes=["kabal-xrd-title-row"],
            styles={"align-items": "flex-start", "gap": f"{GRID}px"},
        )  # fmt: skip
        self.main = pn.Column(
            self.title_row, self.nowl, pn.Row(self.set_cu, self.set_mo, margin=0), self.tabs.bar, self.status_row, self.toolbar, self.tabs.content,
            sizing_mode="stretch_width", margin=0, css_classes=["kabal-xrd-scan-main"],
        )  # fmt: skip
        self._panel = pn.Row(
            side, self.main, sizing_mode="stretch_width", margin=(8, 12), css_classes=["kabal-xrd-scan-view"]
        )

    def _build_properties(self) -> None:
        w = {"margin": (2, 6), "sizing_mode": "stretch_width"}
        self.p_name = pn.widgets.TextInput(name="Name", **w)
        self.p_batch = pn.widgets.TextInput(name="Batch", **w)
        self.p_sample = pn.widgets.TextInput(name="Sample / cell", **w)
        self.p_composition = pn.widgets.AutocompleteInput(
            name="Composition", options=[], restrict=False, min_characters=1, case_sensitive=False,
            css_classes=["kabal-xrd-prop-composition"], **w,
        )  # fmt: skip
        self.p_type = pn.widgets.Select(
            name="Scan type", options={SCAN_TYPE_LABELS.get(t, t): t for t in SCAN_TYPES}, **w
        )
        self.p_exp = pn.widgets.Select(name="Linked experiment (optional)", options={"(none)": ""}, **w)
        self.p_pot = pn.widgets.FloatInput(name="Potential E (V), blank = from cycling", value=None, step=0.01, **w)
        # the state and the cycle are edited only through their chips in the metadata line under the title (ScanStateChips)
        self.p_ref = pn.widgets.TextInput(name="Reference electrode (as stored)", placeholder="e.g. Li/Li+", **w)
        # 2026-11-20: State and Cycle in the form too: ONE stored value (meta["state"], cycle), the same the chips and the Library's
        # "Set state…" write; a change here is stored at once (and confirms a value read from the file name)
        from kabal.core.xrd.evolution import STATE_LABELS as _SL

        self.p_state = pn.widgets.Select(
            name="State", options={_SL[s]: s for s in ("pristine", "discharged", "charged", "unknown")}, value="unknown",
            css_classes=["kabal-xrd-prop-state"], **w,
        )  # fmt: skip
        self.p_cycle = pn.widgets.IntInput(name="Cycle", value=1, start=1, step=1, css_classes=["kabal-xrd-prop-cycle"], **w)
        self._filling_state = False
        self.p_state.param.watch(lambda e: None if self._filling_state else self._state_picked(str(e.new)), "value")
        self.p_cycle.param.watch(lambda e: None if (self._filling_state or not e.new) else self._cycle_picked(int(e.new)), "value")
        self.p_time = pn.widgets.TextInput(name="Timestamp (YYYY-MM-DDTHH:MM:SS)", **w)
        self.p_geom = pn.widgets.Select(name="Geometry", options=list(GEOMETRIES), **w)
        #: entered by hand (the STOE header field is not verified): needed by the "Counts per second" normalisation
        self.p_count = pn.widgets.FloatInput(
            name="Counting time (s per point), blank = unknown", value=None, start=0.0, step=1.0,
            css_classes=["kabal-xrd-prop-count-time"], **w,
        )  # fmt: skip
        self.p_rad = pn.widgets.Select(name="Radiation", options=RADIATION_OPTIONS, value="unknown", **w)
        self.p_ka1 = pn.widgets.FloatInput(name="λ Kα1 (Å)", value=None, step=0.0001, width=116, margin=(2, 6))
        self.p_ka2 = pn.widgets.FloatInput(name="λ Kα2 (Å)", value=None, step=0.0001, width=116, margin=(2, 6))
        self.p_ratio = pn.widgets.FloatInput(
            name="Kα2/Kα1 ratio", value=None, start=0, end=1, step=0.05, sizing_mode="stretch_width", margin=(2, 6)
        )
        self.p_wl_src = pn.pane.HTML("", margin=(0, 6), styles={"font-size": "12px", "color": "#64748b"})
        self.p_notes = pn.widgets.TextAreaInput(name="Notes", height=70, **w)
        self.p_save = pn.widgets.Button(
            name="Save properties",
            button_type="primary",
            width=140,
            margin=(6, 6),
            css_classes=["kabal-xrd-save-props"],
        )
        self.p_delete = pn.widgets.Button(
            name="Delete scan…", button_type="default", width=120, margin=(6, 6), css_classes=["kabal-xrd-delete"]
        )
        self.p_confirm = pn.widgets.Button(
            name="Confirm delete",
            button_type="danger",
            width=130,
            visible=False,
            margin=(6, 6),
            css_classes=["kabal-xrd-confirm-delete"],
        )
        self.p_msg = pn.pane.HTML("", margin=(0, 6), styles={"font-size": "12px"})
        self.p_tokens = pn.pane.HTML("", visible=False, margin=(0, 6), css_classes=["kabal-xrd-filename-tokens"])
        self.p_tokens_btn = pn.widgets.Button(
            name="Confirm values from the filename",
            visible=False,
            margin=(2, 6),
            css_classes=["kabal-xrd-confirm-tokens"],
        )
        self.p_tokens_btn.on_click(lambda _e: self._confirm_tokens())
        # re-read the file-name metadata of existing scans with the current parser (changes shown amber, applied only when ticked)
        self.p_reread_one = pn.widgets.Button(
            name="Re-read filename metadata", width=190, margin=(2, 6), css_classes=["kabal-xrd-reread-one"]
        )
        self.p_reread_all = pn.widgets.Button(
            name="Re-read all scans", width=130, margin=(2, 6), css_classes=["kabal-xrd-reread-all"]
        )
        self.p_reread_list = pn.widgets.CheckBoxGroup(
            name="", options={}, visible=False, margin=(0, 6), css_classes=["kabal-xrd-reread-list"]
        )
        self.p_reread_apply = pn.widgets.Button(
            name="Apply ticked changes",
            button_type="primary",
            width=170,
            visible=False,
            margin=(2, 6),
            css_classes=["kabal-xrd-reread-apply"],
        )
        self.p_reread_info = pn.pane.HTML(
            "", margin=(0, 6), css_classes=["kabal-xrd-reread-info"], styles={"font-size": "12px"}
        )
        self._reread_changes: dict[str, Any] = {}
        self.p_reread_one.on_click(lambda _e: self._reread(all_scans=False))
        self.p_reread_all.on_click(lambda _e: self._reread(all_scans=True))
        self.p_reread_apply.on_click(lambda _e: self._apply_reread())
        self.p_rad.param.watch(self._rad_changed, "value")
        self.p_save.on_click(lambda _e: self._save_properties())
        self.p_delete.on_click(lambda _e: self._ask_delete())
        self.p_confirm.on_click(lambda _e: self._do_delete())
        self.props_box = pn.Column(
            self.p_tokens, self.p_tokens_btn,
            pn.Row(self.p_reread_one, self.p_reread_all, margin=0), self.p_reread_info, self.p_reread_list, self.p_reread_apply, self.p_name, self.p_batch, self.p_sample, self.p_composition, self.p_type, self.p_exp, self.p_pot, self.p_state, self.p_cycle, self.p_ref, self.p_time, self.p_geom, self.p_count,
            self.p_rad, pn.Row(self.p_ka1, self.p_ka2, margin=0), self.p_ratio, self.p_wl_src, self.p_notes, self.p_msg,
            pn.Row(self.p_save, self.p_delete, self.p_confirm, margin=0), margin=0, sizing_mode="stretch_width",
        )  # fmt: skip

    def _group(self, label: str | pn.pane.HTML, *objects: Any, css: str) -> pn.Row:
        """One group of the toolbar: a small muted label on the left (or a ready label pane), the controls after it, all on one line."""
        tag = label if not isinstance(label, str) else pn.pane.HTML(
            f"<span style='font-size:14px; font-weight:400; color:#5b5e64; line-height:32px;'>{html.escape(label)}</span>", margin=0, height=32
        )  # fmt: skip
        return pn.Row(tag, *objects, margin=0, css_classes=[css], styles={"align-items": "center", "flex-wrap": "nowrap", "gap": f"{GRID}px"})

    @staticmethod
    def _divider() -> pn.pane.HTML:
        return pn.pane.HTML(
            "<div style='width:1px; height:32px; background:#d6d3cc;'></div>", margin=(0, GRID, 0, GRID), height=32, css_classes=["kabal-xrd-tb-divider"]
        )

    def _build_toolbar(self) -> None:
        """ONE toolbar row for every tab: View │ Window │ Data (Pattern tab only). 8 px between the controls of a group, 16 px (and a 1 px
        divider) between groups; it wraps by group only when the window is too narrow. The processed version is in the status line below."""
        self.tb_view = self._group("View", self.axis_sel, self.log_y, self.grid, css="kabal-xrd-tb-view")
        self.tb_window = self._group(self.navigator.label, self.navigator.row, css="kabal-xrd-tb-window")
        self.tb_data = self._group("Data", self.pat_view, self.show_peaks, css="kabal-xrd-tb-data")
        self.tb_data_div = self._divider()
        self.toolbar = pn.FlexBox(
            self.tb_view, self._divider(), self.tb_window, self.tb_data_div, self.tb_data,
            margin=(GRID, 0, GRID // 2, 0), css_classes=["kabal-xrd-toolbar"], align_items="center", sizing_mode="stretch_width",
            styles={"row-gap": f"{GRID}px", "column-gap": "0"},
        )  # fmt: skip
        self._tab_changed(None)

    def refresh_stars(self) -> None:
        """★ / ☆ of the panel's star and of the plots' stars."""
        self.star.refresh()
        for st in self._plot_stars:
            st.refresh()

    def _build_pattern_tab(self) -> None:
        self.pat_view = pn.widgets.RadioButtonGroup(
            name="Show", options=PATTERN_VIEWS, value="processed", button_type="default", height=32, margin=0, css_classes=["kabal-xrd-pattern-view"],
            stylesheets=[SEGMENTED_CSS],
        )  # fmt: skip
        self.show_peaks = pn.widgets.Checkbox(
            name="Mark peaks", value=False, height=32, margin=0, css_classes=["kabal-xrd-showpeaks"], stylesheets=[TOOLBAR_CHECK_CSS]
        )
        for wd in (self.pat_view, self.show_peaks):
            wd.param.watch(self._display_changed, "value")
        self.pattern_plot = plot_pane(kind="xrd_pattern", label="XRD pattern")
        self.pattern_plot.param.watch(self._relayout, "relayout_data")
        self.pattern_notes = pn.pane.HTML("", margin=0, css_classes=["kabal-xrd-notes"])
        self.pattern_tab = pn.Column(self.pattern_plot, self.pattern_notes, sizing_mode="stretch_width", margin=0)

    def _build_processing_tab(self) -> None:
        """The scan's ACTIVE processing in four titled sections (Instrument & background, Baseline, Smoothing, Normalisation) with ONE baseline
        section (method + its parameters; the plot on the right previews it live, "Compare methods" overlays the others), and the
        "Save processed pattern" section that stores a named version of the result."""
        self.bl_compare = pn.widgets.Checkbox(
            name="Compare methods", value=False, margin=(4, 6, 0, 6), css_classes=["kabal-xrd-bl-compare"]
        )
        self.bl_full_height = pn.widgets.Checkbox(
            name="Show full peak height", value=False, margin=(4, 6, 0, 6), css_classes=["kabal-xrd-bl-full"]
        )
        for wd in (self.bl_compare, self.bl_full_height):
            wd.param.watch(self._display_changed, "value")
        self.proc.sec_baseline.append(pn.Row(self.bl_compare, self.bl_full_height, margin=0))
        self.baseline_hint = pn.pane.HTML("", visible=False, margin=(2, 0), css_classes=["kabal-xrd-baseline-hint"])
        self.use_suggested = pn.widgets.Button(
            name="Apply suggested baseline (SNIP)",
            visible=False,
            margin=(2, 0),
            css_classes=["kabal-xrd-use-suggested"],
        )
        self.use_suggested.on_click(lambda _e: self._use_baseline(self._candidates()["SNIP"]))
        self.baseline_plot = plot_pane(PLOT_HEIGHT, kind="xrd_processing", label="XRD processing")
        self.baseline_notes = pn.pane.HTML("", margin=0)
        preview = section_card(
            "Baseline preview", self.baseline_plot, self.baseline_notes,
            css="kabal-xrd-sec-comparison", collapsible=False, note="The chosen baseline is drawn live over the pattern; tick “Compare methods” to overlay the other two.",
        )  # fmt: skip
        # saved processed patterns (derived data: the recipe is stored, the arrays are recomputed from the raw points)
        self.sv_name = pn.widgets.TextInput(
            name="Name",
            placeholder="e.g. SNIP 60, smoothed",
            sizing_mode="stretch_width",
            margin=(2, 6),
            css_classes=["kabal-xrd-save-name"],
        )
        self.sv_all = pn.widgets.Checkbox(
            name="Also save for the other scans of this experiment",
            value=True,
            margin=(2, 6),
            css_classes=["kabal-xrd-save-all"],
        )
        self.sv_btn = pn.widgets.Button(
            name="Save processed pattern…", button_type="primary", margin=(4, 6), css_classes=["kabal-xrd-save-version"]
        )
        self.sv_btn.on_click(lambda _e: self._save_version())
        self.sv_msg = pn.pane.HTML("", margin=(0, 6), styles={"font-size": "12px"}, css_classes=["kabal-xrd-save-msg"])
        self.sv_list = pn.widgets.Select(
            name="Saved processed patterns",
            options={},
            sizing_mode="stretch_width",
            margin=(6, 6, 2, 6),
            css_classes=["kabal-xrd-saved-list"],
        )
        self.sv_list.param.watch(lambda _e: self._show_version_info(), "value")
        self.sv_info = pn.pane.HTML("", margin=(0, 6), css_classes=["kabal-xrd-saved-info"])
        self.sv_rename = pn.widgets.TextInput(
            name="Rename to", sizing_mode="stretch_width", margin=(2, 6), css_classes=["kabal-xrd-rename-name"]
        )
        self.sv_rename_btn = pn.widgets.Button(name="Rename", margin=(4, 6), css_classes=["kabal-xrd-rename-version"])
        self.sv_delete_btn = pn.widgets.Button(
            name="Delete", button_type="danger", margin=(4, 6), css_classes=["kabal-xrd-delete-version"]
        )
        self.sv_rename_btn.on_click(lambda _e: self._rename_version())
        self.sv_delete_btn.on_click(lambda _e: self._delete_version())
        self.sec_save = section_card(
            "Save processed pattern", self.sv_name, self.sv_all, self.sv_btn, self.sv_msg, self.sv_list, self.sv_info,
            pn.Row(self.sv_rename, self.sv_rename_btn, self.sv_delete_btn, margin=0, styles={"align-items": "flex-end"}),
            css="kabal-xrd-sec-save",
            note="Saves the processing above as a named version of this scan (derived from the raw data and this recipe; the raw data never change). "
                 "Pattern, Peaks, Phases, Compare and the Dashboard can use it.",
        )  # fmt: skip
        controls = pn.Column(
            self.proc.sec_instrument, self.proc.sec_baseline, self.proc.sec_smooth, self.proc.sec_norm, self.proc.message, self.sec_save,
            width=380, margin=(0, 12, 0, 0), css_classes=["kabal-xrd-proc-controls"],
        )  # fmt: skip
        self.processing_tab = pn.Column(
            pn.Column(self.baseline_hint, self.use_suggested, margin=0, sizing_mode="stretch_width"),
            pn.Row(controls, pn.Column(preview, sizing_mode="stretch_width", margin=0), sizing_mode="stretch_width", margin=0),
            sizing_mode="stretch_width", margin=0,
        )  # fmt: skip

    def _data_selector(self, css: str) -> pn.widgets.RadioButtonGroup:
        sel = pn.widgets.RadioButtonGroup(
            name="Data",
            options=DATA_CHOICES,
            value="processed",
            button_type="default",
            margin=(0, 0, 4, 0),
            css_classes=[css],
        )
        sel.param.watch(self._display_changed, "value")
        return sel

    def _build_peaks_tab(self) -> None:
        self.pk_data = self._data_selector("kabal-xrd-peaks-data")
        self.pk_prom = pn.widgets.FloatInput(
            name="Min. prominence (% of range)", value=2.0, start=0.01, end=100.0, step=0.5, width=190, margin=(0, 6)
        )
        self.pk_dist = pn.widgets.FloatInput(
            name="Min. distance (°)",
            value=xr.DEFAULT_PEAK_MIN_DISTANCE,
            start=0.01,
            end=20.0,
            step=0.05,
            width=130,
            margin=(0, 6),
        )
        self.poisson_k = pn.widgets.FloatInput(
            name="Counting test k (0 = off)", value=xr.pk.POISSON_K, start=0.0, end=50.0, step=0.5, width=170, margin=(0, 6),
            description="A peak is kept when its height above the baseline is greater than k·√(raw counts).", css_classes=["kabal-xrd-poisson-k"],
        )  # fmt: skip
        self.pk_window = pn.widgets.FloatInput(
            name="Fit window (°)", value=xr.DEFAULT_FIT_WINDOW, start=0.1, end=20.0, step=0.1, width=110, margin=(0, 6)
        )
        self.pk_mode = pn.widgets.Select(name="Fit", options=FIT_MODES, value="window", width=250, margin=(0, 6))
        self.pk_k = pn.widgets.FloatInput(
            name="Scherrer K",
            value=0.9,
            start=0.1,
            end=2.0,
            step=0.01,
            width=130,
            margin=(0, 6),
            css_classes=["kabal-xrd-scherrer-k"],
        )
        self.pk_inst = pn.widgets.FloatInput(
            name="Instrumental FWHM (°)",
            value=None,
            start=0.0,
            end=5.0,
            step=0.01,
            width=160,
            margin=(0, 6),
            css_classes=["kabal-xrd-scherrer-inst"],
        )
        self.pk_std = pn.widgets.Select(
            name="…or fit a standard scan", options={"(none)": ""}, width=240, margin=(0, 6)
        )
        self.pk_std_btn = pn.widgets.Button(
            name="Use standard", width=110, margin=(18, 4, 0, 4), css_classes=["kabal-xrd-use-standard"]
        )
        self.pk_std_btn.on_click(lambda _e: self._use_standard())
        self.pk_export = pn.widgets.FileDownload(callback=self._peaks_csv, filename="xrd_peaks.csv", label="Export peak table CSV", button_type="default",
                                                 width=170, margin=(18, 6, 0, 6), css_classes=["kabal-xrd-export-peaks"])  # fmt: skip
        for wd in (self.pk_prom, self.pk_dist, self.poisson_k, self.pk_window, self.pk_mode, self.pk_k, self.pk_inst):
            wd.param.watch(self._display_changed, "value")
        self.peaks_plot = plot_pane(PLOT_HEIGHT - 80, kind="xrd_peaks", label="XRD peaks")
        self.peaks_table = pn.pane.HTML(
            "", margin=(6, 0), sizing_mode="stretch_width", css_classes=["kabal-xrd-peaks-table"]
        )
        self.peaks_notes = pn.pane.HTML("", margin=0)
        self.peaks_tab = pn.Column(
            section_card("Data & detection", self.pk_data, pn.FlexBox(self.pk_prom, self.pk_dist, self.poisson_k, margin=0, align_items="flex-end"), css="kabal-xrd-sec-detect", open=True),
            section_card("Fitting", pn.FlexBox(self.pk_window, self.pk_mode, self.pk_export, margin=0, align_items="flex-end"), css="kabal-xrd-sec-fit"),
            section_card(
                "Crystallite size (Scherrer)", pn.FlexBox(self.pk_k, self.pk_inst, self.pk_std, self.pk_std_btn, margin=0, align_items="flex-end"),
                css="kabal-xrd-sec-scherrer", note="Sizes are shown only when the instrumental FWHM is above 0. K = 0.9 unless you change it.",
            ),
            self.peaks_plot, self.peaks_table, self.peaks_notes, sizing_mode="stretch_width", margin=0,
        )  # fmt: skip

    def _build_phases_tab(self) -> None:
        self.ph_data = self._data_selector("kabal-xrd-phases-data")
        self.ph_search = pn.widgets.TextInput(
            name="",
            placeholder="Search the reference phases…",
            margin=(0, 0, 4, 0),
            sizing_mode="stretch_width",
            css_classes=["kabal-xrd-ref-search"],
        )
        self.ph_search.param.watch(self._ph_filter_changed, "value_input")
        self.ph_refs = pn.widgets.CheckBoxGroup(
            name="", options={}, value=[], margin=(2, 6), css_classes=["kabal-xrd-refs"]
        )
        self.ph_list = pn.Column(self.ph_refs, scroll=True, max_height=PH_LIST_HEIGHT, sizing_mode="stretch_width", margin=0, css_classes=["kabal-xrd-ref-list"],
                                 styles={"border": "1px solid #e3e1dc", "border-radius": "8px", "background": "#ffffff"})  # fmt: skip
        self.ph_legend = pn.pane.HTML("", margin=(2, 0), css_classes=["kabal-xrd-ref-legend"])
        self.ph_mode = pn.widgets.Select(
            name="Tolerance in", options=MATCH_MODES, value="2theta", width=130, margin=(0, 6)
        )
        self.ph_tol = pn.widgets.FloatInput(
            name="Tolerance", value=0.1, start=0.001, end=5.0, step=0.01, width=100, margin=(0, 6)
        )
        self.ph_strong = pn.widgets.FloatInput(
            name="Strong peak ≥ (% of max)", value=10.0, start=0.0, end=100.0, step=1.0, width=170, margin=(0, 6)
        )
        self.ph_file = pn.widgets.FileInput(  # several CIF files at once (2026-11-19)
            accept=xw.REFERENCE_ACCEPT, multiple=True, margin=(2, 6), css_classes=["kabal-xrd-ref-file"]
        )
        self.ph_name = pn.widgets.TextInput(name="Name (one file only)", width=220, margin=(0, 6))
        self.ph_block = xw.structure_picker("kabal-xrd-ref-block")  # round 1128: one CIF, several structures
        self.ph_file.param.watch(lambda _e: setattr(self.ph_block, "visible", False), "value")
        self.ph_add = pn.widgets.Button(
            name="Add to library", width=120, margin=(18, 4, 0, 4), css_classes=["kabal-xrd-ref-add"]
        )
        self.ph_del = pn.widgets.Button(
            name="Remove ticked", width=120, margin=(18, 4, 0, 4), css_classes=["kabal-xrd-ref-del"]
        )
        self.ph_add.on_click(lambda _e: self._add_reference())
        self.ph_del.on_click(lambda _e: self._delete_references())
        # 1123e: "Reference sticks: Show | Hide" (the reference lanes under the pattern; the identification symbols stay)
        from kabal.ui.properties_sidebar import TOGGLE_BUTTON_GROUP_CSS

        self.ph_sticks = pn.widgets.RadioButtonGroup(
            name="Reference sticks", options={"Show": True, "Hide": False}, value=True, button_type="default",
            stylesheets=[TOGGLE_BUTTON_GROUP_CSS], css_classes=["kabal-xrd-ws-sticks"], margin=(2, 6), width=180,
        )  # fmt: skip
        self.ph_sticks_head = pn.pane.HTML("<div style='font-size:12px; font-weight:600; color:#475569;'>Reference sticks</div>",
                                           margin=(4, 6, 0, 6))  # fmt: skip
        for wd in (self.ph_refs, self.ph_mode, self.ph_tol, self.ph_strong, self.ph_sticks):
            wd.param.watch(self._display_changed, "value")
        # 1123i: stick height / scale / minimum / panel height / guide lines
        from types import SimpleNamespace

        from kabal.ui.xrd_ref_display import RefDisplayControls

        self.ph_refdisp = RefDisplayControls(lambda: self._display_changed(SimpleNamespace(obj=None)), css="kabal-xrd-ws-refdisp")
        self.ph_info = pn.pane.HTML("", margin=(4, 6), css_classes=["kabal-xrd-ph-info"])
        # Part 4 (2026-11-19): Identify peaks on this scan against the ticked references
        self.identify = IdentifyControls(lambda: self._identify_changed(), lambda: self._estimate_zero_shift(), css="kabal-xrd-ws-id",
                                         unidentified_default=True, on_add_phase=self._open_library)  # 1123d: "?" shown by default
        self._jump = pn.pane.HTML("", margin=0, width=0, height=0, css_classes=["kabal-xrd-jump"])
        self.phases_plot = plot_pane(PLOT_HEIGHT - 40, kind="xrd_phases", label="XRD phases")
        self.ph_table = pn.pane.HTML(
            "", margin=(6, 0), sizing_mode="stretch_width", css_classes=["kabal-xrd-candidates"]
        )
        self.ph_section = section_card(
            "Reference phases", self.ph_search, self.ph_list, self.ph_legend,  # round 1128: the stick display is in Settings ⚙
            pn.FlexBox(self.ph_file, self.ph_name, self.ph_block, self.ph_add, self.ph_del, margin=0, align_items="flex-end"), self.ph_info,
            css="kabal-xrd-sec-refs", open=True,
        )  # fmt: skip
        # round 1128: the plot first (the toolbar sits right above it), then the Phases card, the peaks line and table and Settings ⚙
        # (identification settings, then the pattern used, the reference sticks and the older candidate ranking); the reference library
        # ("+ Add phase") last
        small = "font-size:12px;color:#5b5e64;"
        self.identify.settings_extra.extend([
            pn.pane.HTML(f"<div style='{small}text-transform:uppercase;letter-spacing:0.04em;font-weight:600;margin-top:8px;'>Pattern used</div>", margin=0),
            self.ph_data,
            pn.pane.HTML(f"<div style='{small}text-transform:uppercase;letter-spacing:0.04em;font-weight:600;margin-top:8px;'>Reference sticks</div>", margin=0),
            self.ph_sticks, self.ph_refdisp.box,
            pn.pane.HTML(f"<div style='{small}text-transform:uppercase;letter-spacing:0.04em;font-weight:600;margin-top:8px;'>Candidate ranking</div>", margin=0),
            pn.pane.HTML(
                f"<div style='{small}'>Candidates are ranked by the fraction of their strong reference peaks that coincide with a "
                "fitted/detected peak of this scan. A high score is a hint to check, not an identification.</div>", margin=0,
            ),
            pn.FlexBox(self.ph_mode, self.ph_tol, self.ph_strong, margin=0, align_items="flex-end", css_classes=["kabal-xrd-sec-match"]),
            self.ph_table,
        ])  # fmt: skip
        self.phases_tab = pn.Column(
            self.phases_plot, self.identify.panel, self.ph_section, self._jump, sizing_mode="stretch_width", margin=0,
            styles={"gap": f"{GRID}px"},
        )  # fmt: skip

    def _open_library(self) -> None:
        """"+ Add phase": open the reference library section (tick phases, add a CIF or peak list) and bring it into view."""
        self.ph_section.toggle(True)
        self._jump_n = getattr(self, "_jump_n", 0) + 1
        self._jump.object = (
            f"<script>/* {self._jump_n} */(function(){{const deep=(r,s)=>{{const w=document.createTreeWalker(r,NodeFilter.SHOW_ELEMENT);"
            "for(let n=w.currentNode;n;n=w.nextNode()){if(n.matches&&n.matches(s))return n;if(n.shadowRoot){const f=deep(n.shadowRoot,s);if(f)return f;}}"
            "return null;};setTimeout(()=>{const el=deep(document,'.kabal-xrd-sec-refs');if(el)el.scrollIntoView({behavior:'smooth',block:'start'});"
            "const i=deep(document,'.kabal-xrd-ref-search input');if(i)i.focus({preventScroll:true});},150);})();</script>"
        )

    # --------------------------------------------------------------------------------------------------------- public

    def panel(self) -> pn.Column:
        return self._panel

    @property
    def svc(self) -> XrdService | None:
        return self.ctx.get_service()

    def show_scan(self, scan_id: str | None) -> None:
        """Open a scan (or the empty state when ``scan_id`` is None / gone)."""
        svc = self.svc
        scan = svc.store.get_scan(scan_id) if (svc and scan_id) else None
        if scan is None:
            self.scan_id, self.scan = None, None
            self.header.object = (
                "<div style='color:#64748b;'>No XRD scan selected. Choose one in the Library or import scans.</div>"
            )
            self.active_line.object = ""
            self.chips_row.visible = False
            for pane in (self.pattern_plot, self.baseline_plot, self.peaks_plot, self.phases_plot):
                pane.object = None
            return
        self.chips_row.visible = True
        self._loading = True
        try:
            self.scan_id, self.scan = scan.scan_id, scan
            self.processing = scan.processing
            self.fits = []
            self.navigator.reset()
            self._load_widgets(scan)
        finally:
            self._loading = False
        self._render_active()

    def refresh(self) -> None:
        """Reload the open scan from the project (after an import, edit or delete elsewhere)."""
        self.show_scan(self.scan_id)

    # ----------------------------------------------------------------------------------------------------- loading

    def _load_widgets(self, scan: XrdScan) -> None:
        svc = self.svc
        assert svc is not None
        pot = svc.potential(scan)
        self.header.object = scan_title_html(scan, pot.note)
        self._show_chips(scan, pot.value_V)
        has_wl = scan.has_wavelength
        self.nowl.visible = self.set_cu.visible = self.set_mo.visible = not has_wl
        # axes
        self.axis_sel.options = AXIS_OPTIONS if has_wl else {"2θ": "2theta"}
        if not has_wl:
            self.axis_sel.value = "2theta"
        self.axis = self.axis_sel.value
        tt = svc.store.get_points(scan.scan_id)[0]
        self.navigator.set_range(float(tt[0]), float(tt[-1]))
        self.navigator.set_axis(self.axis, scan.wavelength)
        self.export_pattern.filename = f"{scan.scan_id}_{scan.name}.csv".replace(" ", "_")
        self.pk_export.filename = f"{scan.scan_id}_{scan.name}_peaks.csv".replace(" ", "_")
        # processing controls
        others = [s for s in svc.store.list_scans() if s.scan_id != scan.scan_id]
        self.proc.set_background_options(others, self.processing.background_scan_id)
        self.proc.set_count_time(scan.time_per_step_s)
        self.proc.set_params(self.processing)
        self._update_active_line()
        self.proc.strip.disabled = not (has_wl and scan.wavelength_ka2_A)
        self.proc.strip.description = (
            "" if not self.proc.strip.disabled else "Kα2 removal needs λ(Kα1) and λ(Kα2): set the radiation first"
        )
        # properties
        self.p_name.value = scan.name
        self.p_batch.value = scan.batch or ""
        self.p_sample.value = scan.sample_name or ""
        self.p_composition.options = svc.store.composition_names()
        self.p_composition.value = scan.composition or ""
        self.p_type.value = scan.scan_type
        exps = svc.catalog.search_experiments()
        self.p_exp.options = {"(none)": ""} | {
            f"{format_base_experiment_label(e)} ({e['experiment_id']})": e["experiment_id"] for e in exps
        }
        self.p_exp.value = scan.experiment_id or ""
        self.p_pot.value = scan.potential_V
        self._fill_state_fields(scan)
        self.p_ref.value = scan.reference_electrode or ""
        self.p_time.value = scan.acquired_at or ""
        self.p_geom.value = scan.geometry or "unknown"
        self.p_count.value = scan.time_per_step_s
        self.p_notes.value = scan.notes or ""
        wl = scan.wavelength
        self.p_rad.value = (
            wl.radiation if wl.known and wl.radiation in RADIATIONS else ("custom" if wl.known else "unknown")
        )
        self.p_ka1.value, self.p_ka2.value, self.p_ratio.value = wl.ka1, wl.ka2, wl.ratio
        self._rad_changed(None)
        self.p_wl_src.object = f"wavelength source: {wl.source}" + (
            f" · ratio source: {wl.ratio_source}" if wl.ratio is not None else ""
        )
        self.p_msg.object = ""
        self.p_reread_list.visible = self.p_reread_apply.visible = False
        self.p_reread_info.object = ""
        self.p_confirm.visible = False
        unconfirmed = dict(scan.unconfirmed_tokens)
        batch, batch_state = svc.store.pending_batch(scan)
        if batch_state == "filename":
            unconfirmed["batch"] = batch  # a scan with no stored batch shows the one its name gives
        self.p_batch.placeholder = batch if batch_state == "filename" and not scan.batch else ""
        self.p_tokens.visible = self.p_tokens_btn.visible = bool(unconfirmed)
        if unconfirmed:
            shown = ", ".join(f"{k} {v:g} V" if k == "potential" else f"{k} {v}" for k, v in unconfirmed.items())
            how = ""
            self.p_tokens.object = (
                f"<div class='kabal-status-badge kabal-badge-amber' style='background:#fef3c7; padding:4px 8px; border-radius:6px; font-size:12px;'>"
                f"From the file name, unconfirmed: {html.escape(shown)}.{html.escape(how)}</div>"
            )  # fmt: skip
        self._baseline_hint(scan)
        self.version_id = ACTIVE
        self._refresh_versions()
        # standard scans / references
        self.pk_std.options = {"(none)": ""} | {f"{s.name} ({s.scan_id})": s.scan_id for s in others}
        self._load_references()
        self.refresh_stars()

    def _update_active_line(self) -> None:
        """The text after "Version: [▾]" in the status line, "· SNIP 60 it. · Kα2 off": the processing that every tab of this scan works
        with (the chosen saved version's recipe, the active processing, or the panel's while a dashboard panel is edited)."""
        ver = self._selected_version()
        lead = "" if ver is not None or self.persist_processing else "panel's own processing: "
        line = f"· {lead}{processing_parts(ver.processing if ver is not None else self.processing)}"
        self.active_line.object = (
            f"<div class='kabal-xrd-active' style='font-size:12px; color:#5b5e64; line-height:24px; white-space:nowrap; overflow:hidden; "
            f"text-overflow:ellipsis;' title='{html.escape(line, quote=True)}'>{html.escape(line)}</div>"
        )

    def _baseline_hint(self, scan: XrdScan) -> None:
        """A suggestion (never applied by itself): patterns without a baseline can get one with a click, and it can be turned off again."""
        suggest = self.processing.baseline == "none"
        self.baseline_hint.visible = self.use_suggested.visible = suggest
        self.baseline_hint.object = (
            "<div style='font-size:12px; color:#475569;'>No baseline is subtracted. A SNIP baseline (60 iterations) usually suits these patterns; "
            "set <b>Baseline</b> to None below to turn it off again.</div>" if suggest else ""
        )  # fmt: skip

    # ---------------------------------------------------------------------------------- editing a dashboard panel

    def begin_spec_edit(self, spec: Any) -> None:
        """Load the settings of an ``xrd_pattern`` panel (data, processing, axis, window, peaks, references; the tab that shows them). Until
        :meth:`end_spec_edit` the processing is the panel's: it is not written to the scan unless the user presses *Set as scan default*."""
        self.persist_processing = False
        self.options_card.visible = True
        d = spec.display
        data = spec.analysis.get("data", "processed")
        self._loading = True
        try:
            self.processing = xr.processing_from_dict(spec.analysis.get("processing"))
            self.proc.set_params(self.processing)
            self.axis_sel.value = (
                d.get("axis", "2theta")
                if self.axis_sel.options and d.get("axis", "2theta") in self.axis_sel.options.values()
                else "2theta"
            )
            self.axis = self.axis_sel.value
            self.navigator.window = list(d["window"]) if d.get("window") else None
            self.navigator.set_axis(self.axis, self.scan.wavelength if self.scan else None)
            self.log_y.value = bool(d.get("log_y"))
            self.grid.value = bool(d.get("show_grid"))
            self.show_peaks.value = bool(d.get("show_peaks"))
            self.pat_view.value = "raw" if data == "raw" else ("both" if d.get("show_raw") else "processed")
            self.pk_data.value = self.ph_data.value = "raw" if data == "raw" else "processed"
            prom, dist = float(d.get("peak_prominence", 0.02)) * 100.0, float(d.get("peak_min_distance", 0.2))
            self.prominence.value = self.pk_prom.value = prom
            self.min_dist.value = self.pk_dist.value = dist
            self.poisson_k.value = d.get("peak_poisson_k") or 0.0
            self.pk_window.value = float(d.get("fit_window", xr.DEFAULT_FIT_WINDOW))
            self.pk_mode.value = d.get("fit_mode", "window")
            refs = [r for r in d.get("references", []) if r in self.ph_refs.options.values()]
            self.ph_refs.value = refs
            self.ph_sticks.value = bool(d.get("show_sticks", True))  # 1123e; older panels: Show
            self.ph_refdisp.apply(d)  # 1123i
            self.tabs.active = 3 if refs else (2 if d.get("show_fits") else 0)
        finally:
            self._loading = False
        self._update_active_line()
        self._baseline_hint(self.scan) if self.scan is not None else None
        self._render_active()

    def end_spec_edit(self) -> None:
        if self.persist_processing:
            return
        self.persist_processing = True
        self.options_card.visible = False
        if self.scan_id is not None:
            self.refresh()  # back to the scan's own stored processing

    def _set_scan_default(self) -> None:
        if self.scan_id is None or self.svc is None:
            return
        try:
            self.svc.store.set_processing(self.scan_id, self.processing)
        except (XrdStoreError, ValueError) as exc:
            self.ctx.notify("error", str(exc))
            return
        self.svc.clear_cache()
        self.ctx.notify("success", "This processing is now the default of the scan.")

    def _reread(self, all_scans: bool) -> None:
        """List what re-reading the file names would change (amber: the new values stay unconfirmed; confirmed values are never overwritten unless ticked)."""
        svc = self.svc
        if svc is None or (not all_scans and self.scan_id is None):
            return
        try:
            changes = svc.store.filename_changes(None if all_scans else [str(self.scan_id)])
        except XrdStoreError as exc:
            self.ctx.notify("error", str(exc))
            return
        self._reread_changes = {c.label: c for c in changes}
        self.p_reread_list.options = list(self._reread_changes)
        self.p_reread_list.value = [c.label for c in changes if not c.locked]
        self.p_reread_list.visible = self.p_reread_apply.visible = bool(changes)
        self.p_reread_info.object = (
            "<div class='kabal-badge-amber' style='background:#fef3c7; padding:4px 8px; border-radius:6px;'>"
            f"{len(changes)} change(s) found. Applied values stay amber until you confirm them; values you confirmed are unticked.</div>"
            if changes else "<span style='color:#15803d;'>The file name gives the same values as the stored ones (or has none to read).</span>"
        )  # fmt: skip

    def _apply_reread(self) -> None:
        svc = self.svc
        if svc is None:
            return
        chosen = [self._reread_changes[k] for k in self.p_reread_list.value if k in self._reread_changes]
        try:
            n = svc.store.apply_filename_changes(chosen)
        except XrdStoreError as exc:
            self.ctx.notify("error", str(exc))
            return
        self.p_reread_list.visible = self.p_reread_apply.visible = False
        self._reread_changes = {}
        self.ctx.library_changed()
        self.refresh()
        self.p_reread_info.object = (
            f"<span style='color:#15803d;'>{n} change(s) applied (amber: confirm them above).</span>"
        )

    def _confirm_tokens(self) -> None:
        if self.scan_id is None or self.svc is None:
            return
        self.svc.store.confirm_batches([self.scan_id])  # a batch only the name gives is stored, as the user's
        self.svc.store.confirm_filename_tokens(self.scan_id)
        self.ctx.library_changed()
        self.refresh()
        self.p_msg.object = "<span style='color:#15803d;'>Confirmed.</span>"

    def _load_references(self) -> None:
        """The library list: filtered by the search box (ticked phases always stay listed), candidates that match marked with ●."""
        svc = self.svc
        if svc is None:
            return
        refs = svc.store.list_references()
        keep = [v for v in self.ph_refs.value if v in {r.ref_id for r in refs}]
        needle = (self.ph_search.value_input or "").strip().casefold()
        matched = getattr(self, "_matched", set())
        opts = {}
        for r in refs:
            if needle and needle not in r.name.casefold() and r.ref_id not in keep:
                continue
            mark = "● " if r.name in matched else ""
            kind = "CIF" if r.source == "cif" else "peak list"
            if r.source == "cif" and (note := temperature_note(cif_temperature(r.content))):  # far from room temperature: a soft note
                kind = f"CIF, {note}"
            opts[f"{mark}{r.name} ({kind})"] = r.ref_id
        was, self._loading = self._loading, True
        try:
            self.ph_refs.options = opts
            self.ph_refs.value = keep
        finally:
            self._loading = was
        set_section_title(self.ph_section, f"Reference phases ({len(refs)})")
        self.ph_legend.object = (
            "<div style='font-size:12px; color:#047857;'>● = candidate that matches the peaks of this scan (see the table below)</div>"
            if matched
            else ""
        )
        notes = []
        if not ph.cif_available():
            notes.append(
                "CIF files need the optional 'gemmi' package (install Kabal with the 'xrd' extra); peak lists (CSV: d, I) work without it."
            )
        if not refs:
            notes.append("The library is empty: add a CIF or a peak list below.")
        elif needle and not opts:
            notes.append("No reference phase matches the search.")
        self.ph_info.object = (
            f"<div style='font-size:12px; color:#9a3412;'>{'<br>'.join(html.escape(n) for n in notes)}</div>"
            if notes
            else ""
        )

    # ------------------------------------------------------------------------------------------------------ callbacks

    def _active_plot(self) -> Any:
        """The plot pane of the active tab (None before the tabs exist)."""
        panes = [getattr(self, n, None) for n in ("pattern_plot", "baseline_plot", "peaks_plot", "phases_plot")]
        tabs = getattr(self, "tabs", None)
        return panes[(tabs.active or 0) if tabs is not None else 0]

    def _tab_changed(self, _event: Any) -> None:
        if getattr(self, "ranges", None) is not None:
            self.ranges.sync()
        # the Data group (Raw | Processed | Both, Mark peaks) belongs to the Pattern tab; Peaks and Phases have their own Data selector
        on_pattern = (self.tabs.active or 0) == 0
        self.tb_data.visible = self.tb_data_div.visible = on_pattern
        if getattr(self, "scan_id", None) is not None:
            self._render_active()

    def _display_changed(self, event: Any) -> None:
        if self._loading:
            return
        if event.obj is self.axis_sel:
            self.axis = self.axis_sel.value
            self.navigator.set_axis(self.axis, self.scan.wavelength if self.scan else None)
        if isinstance(event.obj, (pn.widgets.FloatInput, pn.widgets.IntInput)):
            self._render_deb.trigger()  # ~400 ms after the last change, "updating…" meanwhile
            return
        self._render_deb.cancel()
        self._render_active()

    def _ph_filter_changed(self, _event: Any) -> None:
        self._load_references()

    def _on_window_changed(self) -> None:
        if not self._loading:
            self._render_active()

    def _processing_changed(self, params: ProcessingParams) -> None:
        if self._loading or self.scan_id is None or self.svc is None:
            return
        try:
            if self.persist_processing:
                self.svc.store.set_processing(self.scan_id, params)
            else:
                params.validate()
        except (XrdStoreError, ValueError) as exc:
            self.ctx.notify("error", str(exc))
            return
        self.processing = params
        self.fits = []
        self._update_active_line()
        if self.scan is not None:
            self._baseline_hint(self.scan)
        self._render_active()

    def _add_background_file(self, filename: str, data: bytes) -> None:
        """A file dropped into the holder-background field: stored as a scan tagged "Background (holder/capillary)" and chosen."""
        import tempfile
        from dataclasses import replace
        from pathlib import Path

        from kabal.core.xrd.formats import parse_xrd_file

        if self.scan_id is None or self.svc is None or self.scan is None:
            return
        try:
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / Path(filename).name
                path.write_bytes(data)
                parsed = parse_xrd_file(path)
            bg = self.svc.store.add_scan(
                parsed, name=Path(filename).stem, batch=self.scan.batch, scan_type=BACKGROUND_TYPE
            )
        except Exception as exc:
            logger.exception("Could not add the background file %s", filename)
            self.ctx.notify("error", f"Could not use {filename} as background: {exc}")
            return
        self.ctx.library_changed()
        self.proc.set_background_options(self.svc.store.list_scans(), bg.scan_id)
        self.proc.set_params(replace(self.proc.read(), background_scan_id=bg.scan_id))
        self._processing_changed(self.proc.read())
        self.ctx.notify("success", f"{bg.name} stored as a holder/capillary background and applied.")

    def _use_baseline(self, params: ProcessingParams) -> None:
        """Make a compared baseline the scan's baseline (keeps the other processing settings)."""
        from dataclasses import replace

        self.proc.set_params(replace(self.processing, baseline=params.baseline, poly_order=params.poly_order,
                                     poly_iterations=params.poly_iterations, snip_iterations=params.snip_iterations,
                                     arpls_lambda=params.arpls_lambda, arpls_ratio=params.arpls_ratio))  # fmt: skip
        self._processing_changed(self.proc.read())

    def _relayout(self, event: Any) -> None:
        data = event.new or {}
        if any(k.startswith("xaxis") and k.endswith(".autorange") and data[k] for k in data):
            self.navigator.reset()  # double-click in the plot: back to the whole pattern
            return
        keys = [k for k in data if k.startswith("xaxis") and k.endswith(".range[0]")]
        if not keys or self.scan is None:
            return
        base = keys[0][: -len("[0]")]
        lo, hi = data.get(f"{base}[0]"), data.get(f"{base}[1]")
        if lo is None or hi is None:
            return
        self.navigator.set_from_axis(lo, hi, self.axis, self.scan.wavelength)

    # -------------------------------------------------------------------------------------------------------- render

    def _render_active(self) -> None:
        if self.scan_id is None or self._loading or self.svc is None:
            return
        try:
            tab = self.TABS[self.tabs.active or 0]
            {
                "Pattern": self._render_pattern,
                "Processing": self._render_baseline,
                "Peaks": self._render_peaks,
                "Phases": self._render_phases,
            }[tab]()
            self.refresh_stars()
        except Exception as exc:
            logger.exception("Could not draw the XRD view")
            self.ctx.notify("error", f"Could not draw the pattern: {exc}")

    def _common(self) -> dict[str, Any]:
        return {"axis": self.axis, "window": self.navigator.window, "show_grid": bool(self.grid.value)}

    def _selected_version(self) -> PatternVersion | None:
        if self.version_id == ACTIVE or self.scan_id is None or self.svc is None:
            return None
        return self.svc.store.get_version(self.scan_id, self.version_id)

    @property
    def shown_processing(self) -> ProcessingParams:
        """The recipe behind "Processed" in Pattern / Peaks / Phases: the selected saved version, else the active processing."""
        ver = self._selected_version()
        return ver.processing if ver is not None else self.processing

    def _processing_for(self, data: str) -> ProcessingParams:
        """What a tab draws: the processed pattern (active processing or the chosen saved version), or (``raw``) the counts as measured."""
        return ProcessingParams() if data == "raw" else self.shown_processing

    # ---------------------------------------------------------------------------------------------- saved patterns

    def _refresh_versions(self, select: str | None = None) -> None:
        """Rebuild the version selector and the list of saved patterns of the open scan."""
        if self.scan_id is None or self.svc is None:
            return
        versions = self.svc.store.list_versions(self.scan_id)
        opts = {ACTIVE_LABEL: ACTIVE} | {f"{v.name} (saved)": v.version_id for v in versions}
        keep = select or self.version_id
        was, self._loading = self._loading, True
        try:
            self.version_sel.options = opts
            self.version_id = keep if keep in opts.values() else ACTIVE
            self.version_sel.value = self.version_id
            self.sv_list.options = {v.name: v.version_id for v in versions}
            if self.sv_list.value not in self.sv_list.options.values():
                self.sv_list.value = next(iter(self.sv_list.options.values()), None)
        finally:
            self._loading = was
        self.sv_rename_btn.disabled = self.sv_delete_btn.disabled = not versions
        self._show_version_info()
        self._update_active_line()

    def _show_version_info(self) -> None:
        if self.scan_id is None or self.svc is None or not self.sv_list.value:
            self.sv_info.object = (
                "<div style='font-size:12px; color:#64748b;'>No processed pattern saved for this scan yet.</div>"
            )
            return
        v = self.svc.store.get_version(self.scan_id, self.sv_list.value)
        if v is None:
            self.sv_info.object = ""
            return
        self.sv_rename.value = v.name
        self.sv_info.object = recipe_html(v)

    def _version_changed(self, _event: Any) -> None:
        if self._loading:
            return
        self.version_id = self.version_sel.value or ACTIVE
        self.fits = []
        self._update_active_line()
        self._render_active()

    def _save_version(self) -> None:
        if self.scan_id is None or self.svc is None or self.scan is None:
            return
        store = self.svc.store
        prm = self.proc.read()
        try:
            prm.validate()
            ver = store.save_version(self.scan_id, self.sv_name.value, prm)
            others = []
            if self.sv_all.value and self.scan.experiment_id:
                for other in store.list_scans(experiment_id=self.scan.experiment_id):
                    if other.scan_id == self.scan_id:
                        continue
                    try:
                        store.save_version(other.scan_id, self.sv_name.value, prm)
                        others.append(other.name)
                    except XrdStoreError as exc:
                        self.ctx.notify("warning", f"{other.name}: {exc}")
        except (XrdStoreError, ValueError) as exc:
            self.sv_msg.object = f"<span style='color:#b91c1c;'>{html.escape(str(exc))}</span>"
            self.ctx.notify("error", str(exc))
            return
        self.sv_name.value = ""
        extra = f" and for {len(others)} other scan(s)" if others else ""
        self.sv_msg.object = f"<span style='color:#15803d;'>Saved “{html.escape(ver.name)}”{extra}.</span>"
        self.scan = store.require_scan(self.scan_id)
        self._refresh_versions()
        self.sv_list.value = ver.version_id
        self._show_version_info()

    def _rename_version(self) -> None:
        if self.scan_id is None or self.svc is None or not self.sv_list.value:
            return
        try:
            self.svc.store.rename_version(self.scan_id, self.sv_list.value, self.sv_rename.value)
        except XrdStoreError as exc:
            self.sv_msg.object = f"<span style='color:#b91c1c;'>{html.escape(str(exc))}</span>"
            self.ctx.notify("error", str(exc))
            return
        vid = self.sv_list.value
        self._refresh_versions()
        self.sv_list.value = vid
        self.sv_msg.object = "<span style='color:#15803d;'>Renamed.</span>"

    def _delete_version(self) -> None:
        if self.scan_id is None or self.svc is None or not self.sv_list.value:
            return
        gone = self.sv_list.value
        self.svc.store.delete_version(self.scan_id, gone)
        if self.version_id == gone:
            self.version_id = ACTIVE
        self._refresh_versions()
        self.sv_msg.object = "<span style='color:#15803d;'>Deleted (nothing else changes: the raw data and the active processing are untouched).</span>"
        self._render_active()

    def _render_pattern(self) -> None:
        mode = self.pat_view.value
        out = xr.figure_pattern(
            self.svc, self.scan_id, self._processing_for(mode), self.axis, self.navigator.window, bool(self.log_y.value), bool(self.show_peaks.value),
            float(self.prominence.value or 2.0) / 100.0, float(self.min_dist.value or xr.DEFAULT_PEAK_MIN_DISTANCE), [], mode == "both",
            bool(self.grid.value), "auto", self._poisson(),
        )  # fmt: skip
        self.pattern_plot.object = out.figure
        self.pattern_notes.object = notes_html(out.notes)

    def _poisson(self) -> float | None:
        k = self.poisson_k.value
        return float(k) if k else None

    def _candidates(self) -> dict[str, ProcessingParams]:
        """The three baseline methods with the parameters now in the controls, on top of the active processing."""
        base, cur = _flat(self.processing), self.proc.read()
        return {
            "Polynomial": ProcessingParams(**{**base, "baseline": "poly", "poly_order": cur.poly_order}),
            "SNIP": ProcessingParams(**{**base, "baseline": "snip", "snip_iterations": cur.snip_iterations}),
            "arPLS": ProcessingParams(**{**base, "baseline": "arpls", "arpls_lambda": cur.arpls_lambda, "arpls_ratio": cur.arpls_ratio}),
        }  # fmt: skip

    def _render_baseline(self) -> None:
        cands = self._candidates()
        label_of = {"poly": "Polynomial", "snip": "SNIP", "arpls": "arPLS"}
        chosen = (
            dict(cands)
            if self.bl_compare.value
            else (
                {label_of[self.processing.baseline]: cands[label_of[self.processing.baseline]]}
                if self.processing.baseline in label_of
                else {}
            )
        )
        out = xr.figure_baseline(
            self.svc,
            self.scan_id,
            self.processing,
            chosen,
            self.axis,
            self.navigator.window,
            bool(self.grid.value),
            bool(self.bl_full_height.value),
        )
        self.baseline_plot.object = out.figure
        self.baseline_notes.object = notes_html(out.notes)

    def _scherrer_cfg(self) -> tuple[float, float] | None:
        if self.scan is None or not self.scan.has_wavelength:
            return None
        k, inst = self.pk_k.value, self.pk_inst.value
        return (
            (float(k), float(inst)) if k and inst and inst > 0 else None
        )  # no size without an instrumental FWHM > 0 (or a fitted standard)

    def _render_peaks(self) -> None:
        scan = self.scan
        assert scan is not None
        self.pk_k.disabled = self.pk_inst.disabled = self.pk_std.disabled = (
            self.pk_std_btn.disabled
        ) = not scan.has_wavelength
        out = xr.figure_peaks(
            self.svc, self.scan_id, self._processing_for(self.pk_data.value), float(self.pk_prom.value or 2.0) / 100.0, float(self.pk_dist.value or 0.2),
            float(self.pk_window.value or 1.0), self.pk_mode.value, self.axis, self.navigator.window, bool(self.grid.value), self._poisson(),
        )  # fmt: skip
        self.fits = out.fits
        self.peaks_plot.object = out.figure
        notes = list(out.notes)
        if not scan.has_wavelength:
            notes.append("Scherrer sizes need the X-ray wavelength.")
        elif self._scherrer_cfg() is None:
            notes.append(
                "No Scherrer size is shown until the instrumental FWHM is above 0 (type it, or fit a standard scan); K defaults to 0.9 and is editable. Sizes are approximate (strain is ignored)."
            )
        self.peaks_table.object = peak_table_html(out.fits, scan.wavelength, self._scherrer_cfg())
        self.peaks_notes.object = notes_html(notes)

    def _selected_refs(self) -> list[str]:
        return list(self.ph_refs.value)

    def _identify_changed(self) -> None:
        if self.scan is not None and self.svc is not None and self.TABS[self.tabs.active or 0] == "Phases":
            self._render_phases()

    def _estimate_zero_shift(self) -> float | None:
        if self.scan is None or self.svc is None:
            return None
        return xr.estimate_scan_zero_shift(
            self.svc, self.scan, self._processing_for(self.ph_data.value), self._selected_refs(), self.identify.settings()
        )

    def _render_phases(self) -> None:
        scan = self.scan
        assert scan is not None and self.svc is not None
        self._load_references()
        if not scan.has_wavelength:
            self.phases_plot.object = xp.message_figure("Phase matching needs the X-ray wavelength of this scan.")
            self.ph_table.object = ""
            return
        refs = self._selected_refs()
        # the library list marks candidates with a leading "● "; the Phases card names the phase only (round 1128)
        names = {v: k.removeprefix("● ") for k, v in dict(self.ph_refs.options).items()}
        self.identify.set_phases({names.get(r, r): r for r in refs}, styles=xr.stable_phase_styles(self.svc, refs))  # 1123h
        self.ph_refdisp.set_phases({names.get(r, r): r for r in refs})  # 1123i
        out = xr.figure_pattern(
            self.svc, self.scan_id, self._processing_for(self.ph_data.value), self.axis, self.navigator.window, bool(self.log_y.value), True,
            float(self.prominence.value or 2.0) / 100.0, float(self.min_dist.value or 0.2), refs, False, bool(self.grid.value), "auto", self._poisson(),
            self.identify.settings(), bool(self.ph_sticks.value), self.ph_refdisp.settings(),
        )  # fmt: skip
        self.phases_plot.object = out.figure
        self.identify.show_results(out.identifications, out.phase_styles)
        rows = self._rank_candidates(out.peaks)
        self._matched = {r["Phase"] for r in rows or [] if _is_match(r)} if rows else set()
        self._load_references()
        if rows is None:
            self.ph_table.object = ""
            return
        if not rows:
            self.ph_table.object = "<div style='color:#64748b; font-size:13px;'>Tick reference phases on the left to rank them against this scan.</div>"
            return
        head = list(rows[0])
        th = "".join(
            f"<th style='padding:3px 8px; text-align:left; border-bottom:1px solid #cbd5e1;'>{h}</th>" for h in head
        )
        body = "".join(
            f"<tr class='{'kabal-xrd-match' if _is_match(r) else ''}' style='{'background:#ecfdf5;' if _is_match(r) else ''}'>"
            + "".join(f"<td style='padding:3px 8px;'>{html.escape(str(r[h]))}</td>" for h in head)
            + "</tr>"
            for r in rows
        )
        self.ph_table.object = (
            f"<table class='kabal-xrd-candidate-table' style='border-collapse:collapse; font-size:12.5px;'><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table>"
            + notes_html(out.notes)
        )  # fmt: skip

    def _rank_candidates(self, detected: list[pk.DetectedPeak]) -> list[dict[str, Any]] | None:
        svc, scan = self.svc, self.scan
        assert svc is not None and scan is not None
        refs = self._selected_refs()
        if not refs:
            return []
        tt, _y, _ = svc.store.get_points(scan.scan_id)
        observed = [d.two_theta for d in detected]
        results = []
        for rid in refs:
            try:
                stick = svc.stick(rid, scan.wavelength, (float(tt[0]), float(tt[-1])))
            except Exception as exc:  # noqa: BLE001 - one broken library entry must not hide the others
                self.ctx.notify("warning", f"Reference {rid} could not be evaluated: {exc}")
                continue
            results.append(
                ph.match_phase(
                    observed,
                    stick,
                    (float(tt[0]), float(tt[-1])),
                    float(self.ph_tol.value or 0.1),
                    self.ph_mode.value,
                    float(self.ph_strong.value or 10.0),
                )
            )
        return xp.match_table_rows(ph.rank_candidates(results))

    # ---------------------------------------------------------------------------------------------- spec for the star

    def _star_spec(self, with_provenance: bool) -> Any:
        """The ☆ of the open scan: what the visible tab shows, with everything needed to draw it again (scan, raw / processed, the full
        processing, window, axis and the peak settings), so the dashboard panel looks the same."""
        from kabal.ui.spec_capture import SpecCaptureError

        if self.scan_id is None or self.svc is None:
            raise SpecCaptureError("Open an XRD scan first.")
        tab = self.TABS[self.tabs.active or 0]
        display: dict[str, Any] = {
            "axis": self.axis, "window": self.navigator.window, "log_y": bool(self.log_y.value), "show_grid": bool(self.grid.value),
            "show_peaks": bool(self.show_peaks.value), "peak_prominence": float(self.prominence.value or 2.0) / 100.0,
            "peak_min_distance": float(self.min_dist.value or 0.2), "references": [], "show_raw": False, "peak_poisson_k": self._poisson(),
        }  # fmt: skip
        data = "processed"
        if tab == "Pattern":
            mode = self.pat_view.value
            data, display["show_raw"] = ("raw" if mode == "raw" else "processed"), mode == "both"
        elif tab == "Peaks":
            data = self.pk_data.value
            display.update(
                show_peaks=True, show_fits=True, fit_window=float(self.pk_window.value or 1.0), fit_mode=self.pk_mode.value,
                peak_prominence=float(self.pk_prom.value or 2.0) / 100.0, peak_min_distance=float(self.pk_dist.value or 0.2), log_y=False,
            )  # fmt: skip
        elif tab == "Phases":
            data = self.ph_data.value
            display.update(show_peaks=True, references=self._selected_refs(), show_sticks=bool(self.ph_sticks.value), **self.ph_refdisp.settings())
        try:
            extra: dict[str, Any] = {"data": data}
            if tab == "Phases":
                extra["identify"] = self.identify.settings()
            ver = self._selected_version()
            if ver is not None and data != "raw":
                extra["version"] = {"id": ver.version_id, "name": ver.name, "created_at": ver.created_at}
            return xr.make_spec(
                self.svc,
                "xrd_pattern",
                [self.scan_id],
                self.shown_processing,
                display,
                extra,
                with_provenance=with_provenance,
            )
        except ValueError as exc:
            raise SpecCaptureError(str(exc)) from exc

    # ---------------------------------------------------------------------------------------------------- exports

    def _pattern_csv(self) -> io.StringIO:
        if self.scan_id is None or self.svc is None:
            return io.StringIO("")
        return io.StringIO(self.svc.export_pattern_csv(self.scan_id, self.shown_processing))

    def _peaks_csv(self) -> io.StringIO:
        if self.scan_id is None or self.svc is None:
            return io.StringIO("")
        if not self.fits:
            self._render_peaks()
        setting = f"window {self.pk_window.value} deg, mode {self.pk_mode.value}, prominence {self.pk_prom.value} %, min distance {self.pk_dist.value} deg"
        return io.StringIO(self.svc.export_peaks_csv(self.scan_id, self.fits, setting, self.shown_processing))

    # --------------------------------------------------------------------------------------------- properties actions

    def _rad_changed(self, _event: Any) -> None:
        custom = self.p_rad.value == "custom"
        self.p_ka1.visible = self.p_ka2.visible = custom
        self.p_ratio.visible = self.p_rad.value != "unknown"

    def _quick_radiation(self, name: str) -> None:
        if self.scan_id is None or self.svc is None:
            return
        try:
            self.svc.store.set_wavelength([self.scan_id], Wavelength.from_radiation(name))
            self.svc.clear_cache()
        except XrdStoreError as exc:
            self.ctx.notify("error", str(exc))
            return
        self.ctx.library_changed()
        self.refresh()

    def _show_chips(self, scan: XrdScan, potential_v: float | None) -> None:
        """The metadata line: read-only chips, then the state and cycle chips (amber while unknown / unconfirmed)."""
        svc = self.svc
        batch_state = svc.store.pending_batch(scan)[1] if svc is not None else "manual"
        self.chips_pane.object = scan_chips_html(scan, potential_v, batch_state, include_state=False)
        flags = scan.meta.get("filename_tokens") or {}
        pend = {k for k in ("state", "cycle") if isinstance(flags.get(k), dict) and not flags[k].get("confirmed", True)}
        self.state_chips.set(state_of(scan.meta), scan.cycle, "state" in pend, "cycle" in pend)

    def _state_picked(self, state: str) -> None:
        """A state was picked from the state chip's menu: store it in the open scan at once (this confirms it) and tell the views."""
        self._store_state_or_cycle(lambda store, sid: store.set_scan_state([sid], state))

    def _cycle_picked(self, cycle: int) -> None:
        """A cycle was picked from the cycle chip's menu: store it in the open scan at once (this confirms it)."""
        self._store_state_or_cycle(lambda store, sid: store.set_scan_cycle([sid], cycle))

    def _store_state_or_cycle(self, write: Callable[[Any, str], Any]) -> None:
        if self.scan_id is None or self.svc is None:
            return
        try:
            write(self.svc.store, self.scan_id)
        except XrdStoreError as exc:
            logger.warning("Could not store the state / cycle of %s: %s", self.scan_id, exc)
            self.ctx.notify("error", str(exc))
            return
        self.scan = self.svc.store.require_scan(self.scan_id)
        self._show_chips(self.scan, self.svc.potential(self.scan).value_V)
        self._fill_state_fields(self.scan)  # the form follows a chip pick, and the chips follow the form
        self.ctx.library_changed()

    def reload_state(self) -> None:
        """The scan's state / cycle were changed elsewhere (the Library's "Set state…"): the chips and the form show the stored value."""
        if self.scan_id is None or self.svc is None:
            return
        scan = self.svc.store.get_scan(self.scan_id)
        if scan is None:
            return
        self.scan = scan
        self._show_chips(scan, self.svc.potential(scan).value_V)
        self._fill_state_fields(scan)

    def _fill_state_fields(self, scan: XrdScan) -> None:
        """The form's State and Cycle from the scan; amber while unknown or read from the file name and not confirmed."""
        from kabal.core.xrd.evolution import state_of

        flags = scan.meta.get("filename_tokens") or {}
        pend = {k for k in ("state", "cycle") if isinstance(flags.get(k), dict) and not flags[k].get("confirmed", True)}
        state = state_of(scan.meta)
        self._filling_state = True
        try:
            self.p_state.value = state if state in self.p_state.options.values() else "unknown"
            self.p_cycle.value = int(scan.cycle or 1)
        finally:
            self._filling_state = False
        self.p_state.stylesheets = [AMBER_FIELD_CSS] if (state == "unknown" or "state" in pend) else []
        self.p_cycle.stylesheets = [AMBER_FIELD_CSS] if "cycle" in pend else []

    def _save_properties(self) -> None:
        if self.scan_id is None or self.svc is None:
            return
        store = self.svc.store
        try:
            store.update_scan(
                self.scan_id, name=self.p_name.value, batch=self.p_batch.value, sample_name=self.p_sample.value, composition=self.p_composition.value,
                scan_type=self.p_type.value,
                experiment_id=self.p_exp.value, potential_V=self.p_pot.value, reference_electrode=self.p_ref.value,
                acquired_at=self.p_time.value, geometry=self.p_geom.value, time_per_step_s=self.p_count.value or None, notes=self.p_notes.value,
            )  # fmt: skip
            rad = self.p_rad.value
            ratio = self.p_ratio.value
            if rad == "unknown":
                store.clear_wavelength([self.scan_id])
            elif rad == "custom":
                if not self.p_ka1.value:
                    raise XrdStoreError("Enter λ Kα1 (Å) for a custom radiation.")
                store.set_wavelength(
                    [self.scan_id],
                    Wavelength(
                        self.p_ka1.value,
                        self.p_ka2.value or None,
                        ratio,
                        "user",
                        "user" if ratio is not None else "none",
                    ),
                )
            else:
                cur = store.require_scan(self.scan_id).wavelength
                keep = cur.known and cur.radiation == rad and cur.source == "file" and ratio in (None, cur.ratio)
                if not keep:
                    store.set_wavelength([self.scan_id], Wavelength.from_radiation(rad, "user", ratio))
            self.svc.clear_cache()
        except (XrdStoreError, ValueError) as exc:
            self.p_msg.object = f"<span style='color:#b91c1c;'>{html.escape(str(exc))}</span>"
            self.ctx.notify("error", str(exc))
            return
        self.p_msg.object = "<span style='color:#15803d;'>Saved.</span>"
        self.ctx.library_changed()
        self.refresh()
        self.p_msg.object = "<span style='color:#15803d;'>Saved.</span>"

    def _ask_delete(self) -> None:
        self.p_confirm.visible = True
        self.p_msg.object = "<span style='color:#9a3412;'>This removes the scan and its data from the project (the file on disk is not touched).</span>"

    def _do_delete(self) -> None:
        if self.scan_id is None or self.svc is None:
            return
        sid = self.scan_id
        self.svc.store.delete_scan(sid)
        self.svc.clear_cache()
        self.ctx.notify("success", f"Deleted scan {sid}.")
        self.ctx.scan_deleted(sid)

    # ------------------------------------------------------------------------------------------------ phases actions

    def _use_standard(self) -> None:
        sid = self.pk_std.value
        if not sid or self.svc is None or self.fits is None:
            self.ctx.notify("warning", "Choose a standard scan first.")
            return
        try:
            near = (
                self.fits[0].position
                if self.fits
                else float(self.navigator.window[0] if self.navigator.window else 30.0)
            )
            res = self.svc.pattern(sid, ProcessingParams(baseline="snip"))
            width = pk.instrument_fwhm_from_standard(res.two_theta, res.corrected, near)
        except (ValueError, XrdStoreError) as exc:
            self.ctx.notify("error", str(exc))
            return
        self.pk_inst.value = round(width, 4)

    def _add_reference(self) -> None:
        svc = self.svc
        if svc is None:
            return
        files = xw.uploaded_files(self.ph_file)
        if not files:
            self.ctx.notify("warning", "Choose one or more CIF or peak-list files first.")
            return
        added, errors = svc.add_reference_files(files, self.ph_name.value or "", xw.chosen_structure(self.ph_block))
        if svc.pending_blocks:
            errors = [(f, m) for f, m in errors if f not in svc.pending_blocks]
            self.ctx.notify("warning", xw.offer_structures(self.ph_block, svc.pending_blocks))
        else:
            self.ph_block.visible = False
        for fname, msg in errors:
            self.ctx.notify("error", f"{fname}: {msg}")
        if not added:
            return
        self.ph_name.value = ""
        self.ctx.notify("success", f"Added {len(added)} reference{'s' if len(added) != 1 else ''} to the library: {', '.join(added)}.")
        self._load_references()
        self._render_active()
        self.ctx.references_changed()

    def _delete_references(self) -> None:
        svc = self.svc
        if svc is None or not self.ph_refs.value:
            return
        for rid in list(self.ph_refs.value):
            svc.store.delete_reference(rid)
        svc.clear_cache()
        self._load_references()
        self._render_active()
        self.ctx.references_changed()


def _is_match(row: dict[str, Any]) -> bool:
    """A candidate row of the ranking table that matched at least half of its strong peaks."""
    score = str(row.get("Score", row.get("Matched", "")))
    try:
        return float(score.rstrip("%").split("/")[0]) >= (50.0 if score.endswith("%") else 0.5)
    except ValueError:
        return False


def _flat(p: ProcessingParams) -> dict[str, Any]:
    return {k: getattr(p, k) for k in ProcessingParams.__dataclass_fields__ if k != "extra"}


__all__ = ["XrdContext", "XrdScanView", "peak_table_html", "plot_pane"]
