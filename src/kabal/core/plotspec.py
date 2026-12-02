"""PlotSpec: the versioned, JSON-serialisable *recipe* of one plot (Phase 10, ``docs/phase_10_dashboard_design.md``).

A spec holds the plot kind, the experiment ids, the selection (cycles, direction, spectra), the units, the analysis
parameters, the display options and provenance stamps. It never holds computed data: panels recompute from the caches.

This module is pure (no Panel, DuckDB or UI imports). It defines

* the dataclasses (:class:`PlotSpec` and its parts) and the canonical JSON form (:func:`to_json`, :func:`parse`);
* the per-kind schema of ``analysis`` and ``display`` (:data:`ANALYSIS_FIELDS`, :data:`DISPLAY_FIELDS`) used for
  validation and defaults;
* validation that never raises on bad input: it returns :class:`Issue` objects (:func:`parse`, :func:`validate_against`);
* the spec migration chain (:data:`SPEC_MIGRATIONS`), the forward-compatibility rules (unknown fields are preserved, a newer
  ``spec_version`` or an unknown ``kind`` makes the spec unusable but the stored JSON is kept) and the provenance
  comparison that drives the panel badges (:func:`compare_provenance`).

Enumerations are lower-case ASCII (``"pick"``, ``"after_discharge"``); the views use display strings such as ``"Pick..."``;
:data:`VIEW_ENUMS` maps between the two so the views convert in one place.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from kabal.core.analysis.branch_cycles import BRANCH_MODES, BranchSelection, selection_of
from kabal.core.analysis.dqdv import (
    DEFAULT_DELTA_V_MV,
    DEFAULT_SAVGOL_ORDER,
    DEFAULT_SMOOTHING_WINDOW_MV,
    DELTA_V_RANGE_MV,
    SAVGOL_ORDER_RANGE,
)
from kabal.core.analysis.drt_tracking import FADE_ROBUST_SHARE, LINK_GATE_DECADES, MAX_GAP
from kabal.core.analysis.engine import DEFAULT_KK_THRESHOLD_PCT
from kabal.core.analysis.lin_kk import DEFAULT_C, EXCLUDE_MODES
from kabal.core.curve_colors import clean_overrides
from kabal.core.plot_look import (
    clean_gradient,
    clean_legend_layout,
    clean_legend_names,
    clean_line_styles,
    clean_ranges,
)
from kabal.core.plot_text import clean_plot_text
from kabal.core.reference_electrode import SCALES
from kabal.core.ticks import clean_ticks

SPEC_VERSION = 4  # v4 (Phase 14f, 2026-11-17): the XPS kinds and the retention reference cycle; v3 (Phase 12e): rate_summary

CYCLING_KINDS = ("profile", "dqdv", "capacity_ce", "retention")
EIS_KINDS = ("nyquist", "bode", "kk", "drt_overlay", "drt_cascade", "drt_heatmap", "drt_tracking")
XRD_KINDS = (
    "xrd_pattern",
    "xrd_compare",
    "xrd_cascade",
    "xrd_operando",
    "xrd_peak_track",
    "xrd_soc",
    "xrd_heatmap",
    "xrd_diff",
    "xrd_phase_evol",
    "xrd_window_track",
)
#: Phase 12e: capacity vs rate of a rate series (the Experiment view's Rate capability card)
RATE_KINDS = ("rate_summary",)
#: Phase 14f: one XPS region across sample entries (overlay, stacked) and the chemical-state shares by name; ``experiments`` holds the
#: XPS sample-entry ids (``XPS-0003``) with their names
XPS_KINDS = ("xps_overlay", "xps_stack", "xps_shares")
XPS_X_ORDERS = ("", "potential", "path", "acquisition")
XPS_PATH_DIRECTIONS = ("discharge_first", "charge_first")
XPS_Y_MODES = ("share", "relative")
#: 2026-11-21 (third round): the chart of "Chemical states": grouped bars, or lines with markers (both with ±1σ)
XPS_CHART_TYPES = ("bars", "lines")
XPS_MISSING_MODES = ("nd", "gap", "connect")
KINDS = CYCLING_KINDS + EIS_KINDS + XRD_KINDS + RATE_KINDS + XPS_KINDS
DRT_KINDS = ("drt_overlay", "drt_cascade", "drt_heatmap", "drt_tracking")
#: the kinds with a potential axis: only these depend on the potential scale
POTENTIAL_KINDS = (
    "profile", "dqdv", "xrd_operando", "xrd_peak_track", "xrd_soc", "xrd_heatmap", "xrd_phase_evol", "xrd_window_track",
)  # fmt: skip

CYCLE_MODES = ("all", "first", "last", "one", "pick")  # first / last: Phase 12b round 2 (one Cycles control)
DIRECTIONS = ("both", "charge", "discharge")
CAPACITY_MODES = ("nominal", "specific", "areal")
SPECTRA_BY = ("cycles", "filter")
SPECTRUM_FILTER_MODES = ("all", "before_cycling", "after_discharge", "after_charge", "potential_window")
SPECTRUM_SELECT_MODES = ("all", "one", "pick")
LEGEND_POSITIONS = (
    "auto",
    "top-right",
    "top-left",
    "bottom-right",
    "bottom-left",
    "outside-top",
    "outside-right",
    "hidden",
)
KK_C0_MODES = ("auto", "on", "off")
KK_FIT_TYPES = ("complex", "imag", "real")
LAMBDA_MODES = (
    "gcv",
    "gcvtol",
    "mgcv",
    "rgcv",
    "lcurve",
    "manual",
)  # same values as storage.eis_analysis.LAMBDA_MODES (tested)
DRT_METHODS = ("tr_rbf",)
MARKER_MODES = ("none", "every_decade", "semicircle_tops", "custom")
MARKER_LABEL_ON = ("first_spectrum_only", "all_shown_spectra")
RETENTION_BASES = ("discharge", "charge")
X_MODES = ("cycle", "e_dc", "time")
Y_MODES = ("tau", "f_c")
COLOR_SCALES = ("linear", "sqrt", "log")
TRACK_MATCH = ("by_name", "per_experiment")
XRD_AXES = ("2theta", "d", "Q")
XRD_BASELINES = ("none", "poly", "snip", "arpls")
XRD_NORMALISATIONS = ("none", "max", "area", "peak", "cps", "ref_area")
XRD_TRACK_X = ("potential", "path", "time", "index")
#: the order of the scans in "vs state of charge", the cascade and the heatmap (2026-11-19; core.xrd.path.SCAN_ORDERS)
XRD_SCAN_ORDERS = ("potential", "path", "acquisition")
#: the reaction path's direction (2026-11-20; core.xrd.path.PATH_DIRECTIONS): auto = from the linked cycling data, else discharge first
XRD_PATH_DIRECTIONS = ("auto", "discharge_first", "charge_first")
#: the y-axis labels of the cascade / ordered "vs state of charge" / heatmap (2026-11-20; core.xrd.path.Y_LABEL_MODES). A spec saved
#: before has none: "intensity" (the look it was saved with); new panels from Compare store "potential".
XRD_Y_LABELS = ("potential", "intensity", "name")
#: what the row / trace labels say (2026-11-20, core.xrd.path.LABEL_TEXTS); ``side_names``: also the names right of the plot with
#: "Potential labels" (off by default: the plot keeps its width)
XRD_LABEL_TEXTS = ("state_potential", "potential", "display_name", "full_name")
XRD_EVOL_NORMS = ("max", "first", "none")
XRD_OPERANDO_Y = ("time", "index")
XRD_HEATMAP_NORMS = ("area", "max", "peak", "ref_area")
XRD_HEATMAP_MODES = ("intensity", "difference")  # required: a heatmap of relative intensities has no "none"
XRD_PROFILE_DIRECTIONS = ("charge", "discharge")
XRD_DATA = ("processed", "raw")  # which intensities a panel shows: the processed pattern, or the counts as measured
#: How the patterns of a comparison are put on one scale: ``scan`` = as each scan's own processing says (the default of old specs)
XRD_COMPARE_NORMS = ("scan", "max", "area", "none", "cps", "ref_area")
COLOR_BY = (
    "experiment",
    "cycle",
    "current",
    "experiment_current",
)  # profile / dqdv: one colour per experiment (Compare), per cycle with a colour bar (Experiment), or per rate step (Phase 12b);
#: Compare (Phase 8d review round): ``current`` = one colour per current across the cells, ``experiment_current`` = a hue per cell and
#: shades of it per current. Capacity & CE and Retention take experiment / current / experiment_current.
COMPARE_COLOR_BY = ("experiment", "current", "experiment_current")
#: Phase 12b (first round) "Cycles per step"; replaced by the Cycles control (``cycles.mode`` first / last / one / pick). Still read from
#: specs saved in that round: a spec with ``cycles.mode == "all"`` and another value here is drawn with that cycle mode.
RATE_CYCLES_PER_STEP = ("all", "first", "last", "pick")
#: How Compare matches rate steps across cells (C-rate when every cell has 1C, else current)
RATE_MATCH_BY = ("c_rate", "current")
#: how a current is written in labels, notes and legends (``core.analysis.rate.CURRENT_FORMATS``, 2026-11-19)
CURRENT_FORMATS = ("auto", "current", "c_fraction", "c_decimal", "density")
#: Retention of the Rate capability card (``core.analysis.rate.RETENTION_MODES``, the same values; tested)
RATE_RETENTION_MODES = ("first_step", "step_first_cycle")

#: Display strings of the views <-> spec enumerations (the views convert through these tables only).
VIEW_ENUMS: dict[str, dict[str, str]] = {
    "cycle_mode": {"All": "all", "First": "first", "Last": "last", "One": "one", "Pick...": "pick", "Pick…": "pick"},
    "direction": {"Both": "both", "Charge": "charge", "Discharge": "discharge"},
    "spectrum_filter": {
        "All": "all",
        "Before cycling": "before_cycling",
        "After discharge": "after_discharge",
        "After charge": "after_charge",
        "Potential window": "potential_window",
    },
    "spectrum_select": {"All": "all", "One": "one", "Pick...": "pick", "Pick…": "pick"},
    "marker_mode": {
        "None": "none",
        "Every decade": "every_decade",
        "Semicircle tops": "semicircle_tops",
        "Custom": "custom",
    },
    "marker_label_on": {"First spectrum only": "first_spectrum_only", "All shown spectra": "all_shown_spectra"},
    "x_mode": {"Cycle": "cycle", "E_dc": "e_dc", "Time": "time"},
    "y_mode": {"τ": "tau", "f_c": "f_c"},
    "track_match": {"Match by name": "by_name", "Per experiment": "per_experiment"},
}


def to_spec_enum(table: str, view_value: str) -> str:
    """Spec value of a view display string (raises ``KeyError`` for an unknown string: a programming error)."""
    return VIEW_ENUMS[table][view_value]


def to_view_enum(table: str, spec_value: str) -> str:
    """First display string of the views that maps to ``spec_value``."""
    for shown, value in VIEW_ENUMS[table].items():
        if value == spec_value:
            return shown
    raise KeyError(spec_value)


# ----------------------------------------------------------------------------------------------------------- field schema


@dataclass(frozen=True)
class Field:
    """One validated field of ``analysis`` / ``display``: type, default and limits."""

    type: str  # bool | int | float | str | enum | pair | strlist | json (a free object) | group | scanmap (a dict of groups keyed by scan id)
    default: Any = None
    choices: tuple[str, ...] | None = None
    lo: float | None = None
    hi: float | None = None
    nullable: bool = False
    fields: Mapping[str, Field] | None = None  # for type == "group"


def _f(type_: str, default: Any = None, **kw: Any) -> Field:
    return Field(type_, default, **kw)


#: 1123i: how the reference phases are drawn (core.xrd.stick_display): stick height x, scale, minimum height (% of the row), panel
#: height, and the phases with guide lines (reference ids) above a share of their strongest reflection
_XRD_REF_DISPLAY: dict[str, Field] = {
    "stick_height": _f("float", 1.0, lo=1.0, hi=10.0),
    "stick_scale": _f("enum", "linear", choices=("linear", "sqrt", "log")),
    "stick_min": _f("float", 10.0, lo=0.0, hi=100.0),
    "panel_height": _f("enum", "medium", choices=("small", "medium", "large")),
    "guides": _f("strlist", []),
    "guide_pct": _f("float", 5.0, lo=0.0, hi=100.0),
}

#: 1123c: the "Vertical scale ×" factor of the stacked XRD figures (core.xrd.stack_scale; ×1 = before 1123c) and "Clip at the next trace"
_XRD_STACK_SCALE: dict[str, Field] = {
    "y_scale": _f("float", 1.0, lo=1.0, hi=20.0),
    "clip_next": _f("bool", False),
    "show_scale": _f("bool", False),  # 1123i: "Show vertical scale factor" (appended to the y-axis title); off = no scale note
}


KK_FIELDS: dict[str, Field] = {
    "threshold_pct": _f("float", DEFAULT_KK_THRESHOLD_PCT, lo=0.0, hi=100.0),
    "exclude_flagged": _f("bool", False),
    "exclude_mode": _f("enum", "ends", choices=EXCLUDE_MODES),  # 2026-12-02: "ends" (flagged runs at the two ends) | "any"
    "c0_mode": _f("enum", "auto", choices=KK_C0_MODES),
    "c": _f("float", DEFAULT_C, lo=0.0, hi=1.0),
    "fit_type": _f("enum", "complex", choices=KK_FIT_TYPES),
}
DRT_FIELDS: dict[str, Field] = {
    "method": _f("enum", "tr_rbf", choices=DRT_METHODS),
    "lambda_mode": _f("enum", "gcvtol", choices=LAMBDA_MODES),
    "lam": _f("float", None, lo=0.0, nullable=True),
    "same_lambda": _f("bool", True),
}
TRACKING_FIELDS: dict[str, Field] = {
    "gate_decades": _f("float", LINK_GATE_DECADES, lo=0.0, hi=2.0),
    "max_gap": _f("int", MAX_GAP, lo=0, hi=3),
    "fade_share": _f("float", FADE_ROBUST_SHARE, lo=0.0, hi=1.0),
    "include_before": _f("bool", False),
}
MARKER_FIELDS: dict[str, Field] = {
    "mode": _f("enum", "none", choices=MARKER_MODES),
    "custom": _f("str", "1 MHz, 100 kHz, 1 kHz, 1 Hz, 0.1 Hz"),
    "label_on": _f("enum", "first_spectrum_only", choices=MARKER_LABEL_ON),
}


#: The processing parameters of an XRD panel (the fields of ``core.xrd.processing.ProcessingParams``, resolved at capture time).
XRD_PROCESSING_FIELDS: dict[str, Field] = {
    "background_scan_id": _f("str", None, nullable=True),
    "background_scale": _f("float", 1.0, lo=0.0),
    "strip_ka2": _f("bool", False),
    "ka2_ratio": _f("float", None, lo=0.0, hi=1.0, nullable=True),
    "baseline": _f("enum", "none", choices=XRD_BASELINES),
    "poly_order": _f("int", 3, lo=0, hi=10),
    "poly_iterations": _f("int", 30, lo=1),
    "snip_iterations": _f("int", 60, lo=1),
    "arpls_lambda": _f("float", 1e5, lo=1e-9),
    "arpls_ratio": _f("float", 1e-3, lo=1e-12, hi=0.999),
    "smooth": _f("bool", False),
    "smooth_window": _f("int", 11, lo=3),
    "smooth_order": _f("int", 3, lo=1),
    "normalise": _f("enum", "none", choices=XRD_NORMALISATIONS),
    "norm_peak_two_theta": _f("float", None, lo=0.0, nullable=True),
    "norm_window": _f("pair", None, nullable=True),
}
XRD_TRACKING_FIELDS: dict[str, Field] = {
    "center": _f("float", 28.0, lo=0.0, hi=180.0),
    "window_deg": _f("float", 1.0, lo=0.05, hi=20.0),
    "gate_deg": _f("float", 0.3, lo=0.0, hi=10.0),
    "max_gap": _f("int", 2, lo=0, hi=10),
}
#: The voltage profile beside a state-of-charge figure: which experiment, cycle and direction.
XRD_PROFILE_FIELDS: dict[str, Field] = {
    "experiment_id": _f("str", None, nullable=True),
    "cycle": _f("int", 1, lo=1),
    "direction": _f("enum", "charge", choices=XRD_PROFILE_DIRECTIONS),
}
#: How the rows of an XRD heatmap are normalised (required), and the reference reflection for ``peak``.
XRD_HEATMAP_FIELDS: dict[str, Field] = {
    "normalise": _f("enum", "area", choices=XRD_HEATMAP_NORMS),
    "ref_two_theta": _f("float", None, lo=0.0, hi=180.0, nullable=True),
    "range": _f("pair", None, nullable=True),
    # 2026-11-17: the reference-peak window, the colour clip percentile, intensity or difference to a reference scan
    "ref_window": _f("pair", None, nullable=True),  # degrees 2θ: panels saved before 2026-11-18
    "ref_window_q": _f("pair", None, nullable=True),  # Å⁻¹: the project setting, converted per scan (2026-11-18)
    "clip_pct": _f("float", 99.0, lo=50.0, hi=100.0),
    "mode": _f("enum", "intensity", choices=XRD_HEATMAP_MODES),
    "ref_scan_id": _f("str", None, nullable=True),
    "column_norm": _f("bool", False),  # every 2θ column scaled to its own maximum over the scans (not with "difference")
    "noise_k": _f("float", 3.0, lo=0.0, hi=100.0),  # √ / log scales and column mode: values below k × noise are black
    # 2026-11-19: manual saturation (100 = off) and the two-scale colour bar (split at a % of the maximum)
    "saturate_pct": _f("float", 100.0, lo=1.0, hi=100.0),
    "colour_mode": _f("enum", "single", choices=("single", "two_scale")),
    "split_pct": _f("float", 20.0, lo=0.1, hi=99.9),
}
#: "Identify peaks" (2026-11-19, core.xrd.identify): on / off, the tolerance (degrees 2θ for Cu Kα1, matched in Q), the zero shift, the k
#: strongest lines checked, the intensity term, the score threshold for symbols, the phases known present (matched first) and those always shown.
XRD_IDENTIFY_FIELDS: dict[str, Field] = {
    "enabled": _f("bool", False),
    "tolerance_deg": _f("float", 0.15, lo=0.001, hi=5.0),
    "zero_shift_deg": _f("float", 0.0, lo=-5.0, hi=5.0),
    "k": _f("int", 5, lo=1, hi=50),
    "use_intensity": _f("bool", True),
    "threshold": _f("float", 0.5, lo=0.0, hi=1.0),
    "known": _f("strlist", []),
    "shown": _f("strlist", []),
    # 2026-11-20: semi-quantification (core.xrd.semiquant; never wt%): the internal standard (a reference id, matched first like a known
    # phase), what is shown (phase signal share / relative to the internal standard) and against what (stacked bars, reaction path, potential)
    "internal_standard": _f("str", None, nullable=True),
    "semiquant": _f("enum", "share", choices=("share", "standard")),
    "semiquant_x": _f("enum", "bars", choices=("bars", "path", "potential")),
    # round 1123d: what is drawn. "?" on the peaks no phase explains (null = the place's default: off in Compare and its panels, on in
    # the workspace's identification step) and the reference ids whose markers are hidden (every phase with a matched peak is drawn)
    "show_unidentified": _f("bool", None, nullable=True),
    "hidden": _f("strlist", []),
    # round 1123g: noise-based detection (prominence >= N x local noise sigma, FWHM >= min width; never relative to the scan maximum),
    # the cross-scan tracking of weak peaks (on by default) and whether weak peaks enter the semi-quantification (off by default)
    "sensitivity": _f("float", 4.0, lo=2.0, hi=10.0),
    "min_width_deg": _f("float", 0.05, lo=0.0, hi=2.0),
    "track": _f("bool", True),
    "include_weak": _f("bool", False),
    # round 1123h: how weak (tracked) peaks are drawn: hollow with a "(weak)" legend entry, like the detected ones, or not at all
    "weak_style": _f("enum", "hollow", choices=("hollow", "same", "hide")),
}
#: The reference scan of a difference plot (every other scan is shown minus this one), whether each scan is shifted in 2θ to the
#: reference first, and the smoothing window (points; 0 = off) of the difference.
XRD_DIFF_FIELDS: dict[str, Field] = {
    "reference_scan_id": _f("str", None, nullable=True),
    "align": _f("bool", False),
    "smooth": _f("int", 0, lo=0, hi=201),
}
#: Phase evolution: the integration window around each phase's strongest reflection, and how the areas are put on one scale.
XRD_EVOL_FIELDS: dict[str, Field] = {
    "window_deg": _f("float", 1.0, lo=0.1, hi=20.0),
    "normalise": _f("enum", "max", choices=XRD_EVOL_NORMS),
}
#: The saved processed pattern a single-pattern panel was made from (the processing itself is stored in full next to it).
XRD_VERSION_FIELDS: dict[str, Field] = {
    "id": _f("str", None, nullable=True),
    "name": _f("str", None, nullable=True),
    "created_at": _f("str", None, nullable=True),
}
_XRD_PROC = {"processing": _f("group", fields=XRD_PROCESSING_FIELDS)}
#: Phase 11c: a comparison carries each scan's active processing (captured when the panel was made) and the scans shown as measured.
_XRD_SCANS = {
    "raw_scans": _f("strlist", []),
    "patterns": _f(
        "strlist", []
    ),  # which pattern each scan was drawn from: "SCAN|raw", "SCAN|active" or "SCAN|V1|name"
    "scan_processing": Field("scanmap", fields=XRD_PROCESSING_FIELDS),
}
_XRD_VIEW = {
    "axis": _f("enum", "2theta", choices=XRD_AXES),
    "window": _f("pair", None, nullable=True),  # [low, high] in degrees 2θ; null = the full range
    "norm_window": _f("pair", None, nullable=True),  # the reference-peak window of "Reference peak (area)" (2026-11-17), degrees 2θ
    "norm_window_q": _f("pair", None, nullable=True),  # the same window in Q (Å⁻¹), converted per scan (2026-11-18)
    "log_y": _f("bool", False),
}

_GRID = {"show_grid": _f("bool", False)}
#: The Current section of the cycling kinds (Phase 12b): the chosen rate steps (``core.analysis.rate.step_key``: ``role:current``;
#: empty = all steps), which cycles of each step, and the positions for ``pick``. A spec saved before 12b gets these defaults (= no
#: restriction), so it renders as before.
RATE_SELECTION_FIELDS: dict[str, Field] = {
    "steps": _f("strlist", []),
    "match_by": _f("enum", "c_rate", choices=RATE_MATCH_BY),
    "cycles_per_step": _f("enum", "all", choices=RATE_CYCLES_PER_STEP),  # deprecated (see RATE_CYCLES_PER_STEP)
    "pick": _f("str", ""),  # deprecated, with cycles_per_step
    "current_format": _f("enum", "auto", choices=CURRENT_FORMATS),
}
#: "Treat cycle N as cycle 1" as saved with a panel (``core.analysis.cycle_origin``): ``{experiment id: {"cycle": N}}``, only for the
#: experiments that are renumbered, so a panel keeps its look when the experiment's own setting changes later
_ORIGINS = {"cycle_origins": _f("scanmap", fields={"cycle": _f("int", 1, lo=1)})}
#: The potential window of the cycling kinds (2026-11-19, ``core.analysis.potential_window``): ``low`` / ``high`` in volts (null = open)
#: on ``scale`` (``reference`` / ``li``, the scale it was typed in); only what happens inside it counts. Absent = no window.
POTENTIAL_WINDOW_FIELDS: dict[str, Field] = {
    "low": _f("float", None, nullable=True),
    "high": _f("float", None, nullable=True),
    "scale": _f("enum", "reference", choices=SCALES),
}
_WINDOW = {"potential_window": _f("group", fields=POTENTIAL_WINDOW_FIELDS)}
_RATE = {"rate": _f("group", fields=RATE_SELECTION_FIELDS), **_ORIGINS, **_WINDOW}
#: Separate cycle selection for the charge and discharge branches of the profile and dQ/dV plots (round 1123b,
#: ``core.analysis.branch_cycles``): ``mode`` same (both branches of the Cycles control's cycles) | separate (``charge`` / ``discharge``
#: pick texts, displayed cycle numbers). A spec saved before has none: "same", the look it was saved with.
BRANCH_FIELDS: dict[str, Field] = {
    "mode": _f("enum", "same", choices=BRANCH_MODES),
    "charge": _f("str", ""),
    "discharge": _f("str", ""),
}
_BRANCHES = {"branches": _f("group", fields=BRANCH_FIELDS)}
_LEGEND = {"legend_position": _f("enum", "auto", choices=LEGEND_POSITIONS)}
_KK = {"kk": _f("group", fields=KK_FIELDS)}
_DRT = {"drt": _f("group", fields=DRT_FIELDS)}
_TAU = {"tau_min": _f("float", None, lo=0.0, nullable=True), "tau_max": _f("float", None, lo=0.0, nullable=True)}

#: Phase 14f: the region compared across samples and how (``ui/xps_compare_render``)
XPS_SHOW = ("data", "subtracted")
XPS_NORMS = ("none", "max", "area")
XPS_ALIGN_MODES = ("off", "peak")
XPS_ALIGN_TARGETS = ("first", "typed")
XPS_SHARES_X = ("samples", "potential")
XPS_ALIGN_FIELDS: dict[str, Field] = {
    "mode": _f("enum", "off", choices=XPS_ALIGN_MODES),
    "window": _f("pair", None, nullable=True),
    "target": _f("enum", "first", choices=XPS_ALIGN_TARGETS),
    "target_eV": _f("float", None, nullable=True),
}
#: what each XPS sample contributed when the panel was saved (``ui/xps_compare_render.capture_snapshot``); empty = follow the samples
#: 2026-11-21, named analyses: which analysis of each sample the panel draws ("" = the ★ primary of each sample; else an analysis
#: name, matched in each sample, the primary where a sample has no analysis of that name)
#: 2026-11-22: ``pass_energy`` = the pass energy (eV) of the spectra shown; None = each sample's copy in use (plots saved before)
_XPS_SNAPSHOT = {"snapshot": _f("json", {}), "xps_analysis": _f("str", ""), "pass_energy": _f("float", None, lo=0.0, nullable=True)}
_XPS_REGION = {
    **_XPS_SNAPSHOT,
    "samples": _f("strlist", []),
    "line": _f("str", ""),
    "show": _f("enum", "data", choices=XPS_SHOW),
    "normalise": _f("enum", "none", choices=XPS_NORMS),
    "align": _f("group", fields=XPS_ALIGN_FIELDS),
}

ANALYSIS_FIELDS: dict[str, dict[str, Field]] = {
    "profile": {**_RATE, **_BRANCHES},
    "dqdv": {
        **_RATE,
        **_BRANCHES,
        "delta_v_mV": _f("float", DEFAULT_DELTA_V_MV, lo=DELTA_V_RANGE_MV[0], hi=DELTA_V_RANGE_MV[1]),
        "smoothing_window_mV": _f("float", DEFAULT_SMOOTHING_WINDOW_MV, lo=0.0),
        "savgol_order": _f("int", DEFAULT_SAVGOL_ORDER, lo=SAVGOL_ORDER_RANGE[0], hi=SAVGOL_ORDER_RANGE[1]),
        "peak_prominence": _f("float", 0.05, lo=0.0),
        "max_peaks": _f("int", 3, lo=0, hi=50),
    },
    "capacity_ce": dict(_RATE),
    "rate_summary": {"retention_mode": _f("enum", "first_step", choices=RATE_RETENTION_MODES), **_ORIGINS, **_WINDOW},
    "xps_overlay": dict(_XPS_REGION),
    "xps_stack": dict(_XPS_REGION),
    "xps_shares": {
        **_XPS_SNAPSHOT, "samples": _f("strlist", []), "line": _f("str", ""), "x_mode": _f("enum", "samples", choices=XPS_SHARES_X),
        # 2026-11-21: the x order of the samples ("" = from the older x_mode: potential, else the reaction path), "Reverse axis" (Potential),
        # the reaction path's direction, and the y quantity: % of the region or relative to a component ("state:<name>") or line ("line:<line>")
        "x_order": _f("enum", "", choices=XPS_X_ORDERS), "reverse": _f("bool", False),
        "path_direction": _f("enum", "discharge_first", choices=XPS_PATH_DIRECTIONS),
        "y_mode": _f("enum", "share", choices=XPS_Y_MODES), "y_ref": _f("str", ""),
    },
    "retention": {
        **_RATE,
        # 0 = each experiment's own reference (2026-11-17); ``reference_cycles`` = the cycle used for each experiment when saved
        "reference_cycle": _f("int", 1, lo=0),
        "retention_basis": _f("enum", "discharge", choices=RETENTION_BASES),
        "skip_partial_first": _f("bool", True),  # skip a partial cycle 1 when choosing each experiment's own reference (2026-11-17)
        "reference_cycles": _f("scanmap", fields={"cycle": _f("int", 1, lo=1)}),
    },
    "nyquist": dict(_KK),
    "bode": dict(_KK),
    "kk": dict(_KK),
    "drt_overlay": {**_KK, **_DRT},
    "drt_cascade": {**_KK, **_DRT},
    "drt_heatmap": {**_KK, **_DRT},
    "drt_tracking": {**_KK, **_DRT, "tracking": _f("group", fields=TRACKING_FIELDS)},
    "xrd_pattern": {
        **_XRD_PROC,
        "data": _f("enum", "processed", choices=XRD_DATA),
        "version": _f("group", fields=XRD_VERSION_FIELDS),
        "identify": _f("group", fields=XRD_IDENTIFY_FIELDS),
    },
    "xrd_compare": {**_XRD_PROC, **_XRD_SCANS},
    "xrd_cascade": {**_XRD_PROC, **_XRD_SCANS, "identify": _f("group", fields=XRD_IDENTIFY_FIELDS)},
    "xrd_operando": {**_XRD_PROC, **_XRD_SCANS},
    "xrd_peak_track": {**_XRD_PROC, **_XRD_SCANS, "tracking": _f("group", fields=XRD_TRACKING_FIELDS)},
    "xrd_soc": {**_XRD_PROC, **_XRD_SCANS, "profile": _f("group", fields=XRD_PROFILE_FIELDS), "identify": _f("group", fields=XRD_IDENTIFY_FIELDS)},
    "xrd_heatmap": {**_XRD_PROC, **_XRD_SCANS, "heatmap": _f("group", fields=XRD_HEATMAP_FIELDS)},
    # 2026-11-17: named 2θ windows ("name: from–to" per line), the reference-peak window and whether areas are relative to it
    "xrd_window_track": {
        **_XRD_PROC, **_XRD_SCANS, "windows": _f("strlist", []), "ref_window": _f("pair", None, nullable=True),
        "windows_q": _f("strlist", []), "ref_window_q": _f("pair", None, nullable=True),  # 2026-11-18: in Q (Å⁻¹); the two above are legacy 2θ
        "relative_to_ref": _f("bool", True),
    },
    "xrd_diff": {**_XRD_PROC, **_XRD_SCANS, "diff": _f("group", fields=XRD_DIFF_FIELDS)},
    "xrd_phase_evol": {**_XRD_PROC, **_XRD_SCANS, "evolution": _f("group", fields=XRD_EVOL_FIELDS)},
}
DISPLAY_FIELDS: dict[str, dict[str, Field]] = {
    # 2026-12-01: "show_all_cycles" draws every cycle with Cycles = All (off: at most 20, first / last / each step's ends / evenly spaced)
    "profile": {"color_by": _f("enum", "experiment", choices=COLOR_BY), "show_all_cycles": _f("bool", False), **_GRID, **_LEGEND},
    "dqdv": {
        "color_by": _f("enum", "experiment", choices=COLOR_BY),
        "show_all_cycles": _f("bool", False),
        **_GRID,
        "show_peaks": _f("bool", False),
        **_LEGEND,
    },
    "capacity_ce": {
        "show_ce": _f("bool", True),
        "ce_autoscale": _f("bool", False),
        "ce_range": _f("pair", [80.0, 102.0]),
        "show_incomplete_cycles": _f("bool", False),
        "show_earlier_cycles": _f("bool", False),
        "connect_steps": _f("bool", False),  # "Connect across steps" (2026-11-19): the line is cut at every current step by default
        "show_rate_bands": _f("bool", True),
        "color_by": _f("enum", "experiment", choices=COMPARE_COLOR_BY),
        **_GRID,
        **_LEGEND,
    },
    "retention": {
        "show_incomplete_cycles": _f("bool", False), "show_earlier_cycles": _f("bool", False), "connect_steps": _f("bool", False),
        "color_by": _f("enum", "experiment", choices=COMPARE_COLOR_BY), **_GRID, **_LEGEND,
    },
    "rate_summary": {"show_retention": _f("bool", True), **_GRID},
    "xps_overlay": dict(_GRID),
    "xps_stack": {"offset": _f("float", 0.3, lo=0.0, hi=5.0), **_GRID},
    # round 1122c: "Missing values" (n.d. | gap | connect over gaps) and "Show upper bound" of a not-detected state
    "xps_shares": {
        "chart": _f("enum", "bars", choices=XPS_CHART_TYPES), "missing": _f("enum", "nd", choices=XPS_MISSING_MODES),
        "show_bound": _f("bool", False), **_GRID,
    },
    "nyquist": {
        "normalize_area": _f("bool", False),
        "equal_axes": _f("bool", True),
        "exclude_negative_z_re": _f("bool", False),
        "max_z_re": _f("float", None, lo=0.0, nullable=True),
        "frequency_markers": _f("group", fields=MARKER_FIELDS),
        **_GRID,
        **_LEGEND,
    },
    "bode": {"normalize_area": _f("bool", False), **_GRID},
    "kk": {**_GRID, **_LEGEND},
    "drt_overlay": {"show_sensitivity": _f("bool", False), "show_peaks": _f("bool", True), **_GRID, **_LEGEND},
    "drt_cascade": {
        "offset": _f("float", None, lo=0.0, nullable=True),
        "normalize": _f("bool", False),
        **_TAU,
        "show_peaks": _f("bool", True),
        **_GRID,
    },
    "drt_heatmap": {
        "x_mode": _f("enum", "cycle", choices=X_MODES),
        "true_spacing": _f("bool", False),
        "color_scale": _f("enum", "sqrt", choices=COLOR_SCALES),
        "normalize_per_spectrum": _f("bool", False),
        **_TAU,
        "include_before": _f("bool", True),
        "show_peaks": _f("bool", False),
        **_GRID,
    },
    "drt_tracking": {
        "y_mode": _f("enum", "tau", choices=Y_MODES),
        "x_mode": _f("enum", "cycle", choices=X_MODES),
        "track_match": _f("enum", "by_name", choices=TRACK_MATCH),
        **_GRID,
    },
    "xrd_pattern": {
        **_XRD_VIEW,
        "show_peaks": _f("bool", False),
        "peak_prominence": _f("float", 0.02, lo=0.0, hi=1.0),
        "peak_min_distance": _f("float", 0.2, lo=0.0, hi=20.0),
        "peak_poisson_k": _f("float", 3.0, lo=0.0, hi=50.0, nullable=True),  # counting-statistics test; null / 0 = off
        "show_fits": _f("bool", False),  # the Peaks tab: the fitted profiles are drawn over the pattern
        "fit_window": _f("float", 1.0, lo=0.1, hi=20.0),
        "fit_mode": _f("enum", "window", choices=("window", "peak")),
        "references": _f("strlist", []),
        "show_sticks": _f("bool", True),  # 1123e: "Reference sticks: Show | Hide" (the reference lanes under the patterns)
        **_XRD_REF_DISPLAY,
        "show_raw": _f("bool", False),
        **_GRID,
        **_LEGEND,
    },
    "xrd_compare": {
        **_XRD_VIEW,
        "normalise": _f("enum", "scan", choices=XRD_COMPARE_NORMS),
        # Phase 10b: reference phases in lanes under the overlay (older panels: none)
        "references": _f("strlist", []),
        "show_sticks": _f("bool", True),  # 1123e: "Reference sticks: Show | Hide" (the reference lanes under the patterns)
        **_XRD_REF_DISPLAY,
        "measured_mode": _f("enum", "sticks", choices=("sticks", "pattern")),  # 1123j: sticks; the profile is an opt-in
        **_GRID,
        **_LEGEND,
    },
    "xrd_cascade": {
        **_XRD_VIEW,
        "normalise": _f("enum", "scan", choices=XRD_COMPARE_NORMS),
        "offset": _f("float", None, lo=0.0, nullable=True),
        **_XRD_STACK_SCALE,
        "references": _f("strlist", []),
        "show_sticks": _f("bool", True),  # 1123e: "Reference sticks: Show | Hide" (the reference lanes under the patterns)
        **_XRD_REF_DISPLAY,
        "measured_mode": _f("enum", "sticks", choices=("sticks", "pattern")),  # 1123j: sticks; the profile is an opt-in
        "order": _f("enum", "potential", choices=XRD_SCAN_ORDERS),
        "path_direction": _f("enum", "auto", choices=XRD_PATH_DIRECTIONS),
        "y_labels": _f("enum", "intensity", choices=XRD_Y_LABELS),
        "label_text": _f("enum", "state_potential", choices=XRD_LABEL_TEXTS),
        "side_names": _f("bool", False),
        **_GRID,
    },
    "xrd_diff": {**_XRD_VIEW, "normalise": _f("enum", "max", choices=XRD_COMPARE_NORMS), **_GRID},
    "xrd_soc": {
        "axis": _f("enum", "2theta", choices=XRD_AXES),
        "window": _f("pair", None, nullable=True),
        "normalise": _f("enum", "scan", choices=XRD_COMPARE_NORMS),
        "references": _f("strlist", []),
        "show_sticks": _f("bool", True),  # 1123e: "Reference sticks: Show | Hide" (the reference lanes under the patterns)
        **_XRD_REF_DISPLAY,
        "measured_mode": _f("enum", "sticks", choices=("sticks", "pattern")),  # 1123j: sticks; the profile is an opt-in
        "order": _f("enum", "potential", choices=XRD_SCAN_ORDERS),
        "path_direction": _f("enum", "auto", choices=XRD_PATH_DIRECTIONS),
        "y_labels": _f("enum", "intensity", choices=XRD_Y_LABELS),
        "label_text": _f("enum", "state_potential", choices=XRD_LABEL_TEXTS),
        "side_names": _f("bool", False),
        **_XRD_STACK_SCALE,
        **_GRID,
    },
    "xrd_heatmap": {
        "axis": _f("enum", "2theta", choices=XRD_AXES),  # 2026-11-18: Q / d use each scan's own wavelength
        "window": _f("pair", None, nullable=True),
        "color_scale": _f("enum", "sqrt", choices=COLOR_SCALES),
        "order": _f("enum", "potential", choices=XRD_SCAN_ORDERS),
        "path_direction": _f("enum", "auto", choices=XRD_PATH_DIRECTIONS),
        "y_labels": _f("enum", "intensity", choices=XRD_Y_LABELS),
        "label_text": _f("enum", "state_potential", choices=XRD_LABEL_TEXTS),
        **_GRID,
    },
    "xrd_operando": {
        "window": _f("pair", None, nullable=True),
        "y_mode": _f("enum", "time", choices=XRD_OPERANDO_Y),
        "color_scale": _f("enum", "sqrt", choices=COLOR_SCALES),
        "show_voltage": _f("bool", True),
        **_GRID,
    },
    "xrd_peak_track": {"x_mode": _f("enum", "potential", choices=XRD_TRACK_X), **_GRID},
    "xrd_window_track": {"x_mode": _f("enum", "potential", choices=XRD_TRACK_X), "axis": _f("enum", "2theta", choices=XRD_AXES), **_GRID},
    "xrd_phase_evol": {
        "x_mode": _f("enum", "potential", choices=XRD_TRACK_X),
        "references": _f("strlist", []),
        "path_direction": _f("enum", "auto", choices=XRD_PATH_DIRECTIONS),
        **_GRID,
    },
}

_ENVELOPE_KEYS = (
    "spec_version", "kind", "title", "experiments", "cycles", "direction", "units", "spectra", "analysis", "display",
    "style_id", "provenance", "potential_scale", "curve_colors", "curve_gradient", "axis_ranges", "curve_styles", "legend_names",
    "axis_ticks", "legend_layout", "plot_text",
)  # fmt: skip
#: what only changes how a plot looks (not what it plots): left out of :func:`recipe_key`
LOOK_KEYS = ("curve_colors", "curve_gradient", "axis_ranges", "curve_styles", "legend_names", "axis_ticks", "legend_layout", "plot_text")


# ----------------------------------------------------------------------------------------------------------- dataclasses


@dataclass(frozen=True)
class ExperimentRef:
    """An experiment by id, with the display name seen when the spec was saved (shown if the experiment is gone)."""

    id: str
    name: str = ""


@dataclass(frozen=True)
class CycleSelection:
    """Cycles as the user typed them: ``mode`` all / one / pick; ``pick`` is the expression ("1, 5, 10-20")."""

    mode: str = "all"
    one: int = 1
    pick: str = ""


@dataclass(frozen=True)
class SpectrumFilterSpec:
    """The EIS workspace spectrum filter (``core.analysis.eis_select.SpectrumFilter``) with spec enumerations."""

    mode: str = "all"
    target_V: float | None = None
    tol_V: float = 0.05


@dataclass(frozen=True)
class SpectrumSelect:
    """All / One / Pick applied to the filtered spectra (1-based positions)."""

    mode: str = "all"
    one: int = 1
    pick: str = ""


@dataclass(frozen=True)
class SpectraSpec:
    """EIS spectra selection: ``by == "cycles"`` follows the spec's cycles / direction, ``"filter"`` uses filter + select."""

    by: str = "cycles"
    filter: SpectrumFilterSpec = field(default_factory=SpectrumFilterSpec)
    select: SpectrumSelect = field(default_factory=SpectrumSelect)


@dataclass(frozen=True)
class PlotSpec:
    """One plot recipe. ``analysis`` and ``display`` are plain dicts validated against the per-kind schema."""

    kind: str
    experiments: tuple[ExperimentRef, ...]
    spec_version: int = SPEC_VERSION
    title: str | None = None
    cycles: CycleSelection = field(default_factory=CycleSelection)
    direction: str = "both"
    capacity_mode: str = "nominal"
    spectra: SpectraSpec | None = None
    analysis: dict[str, Any] = field(default_factory=dict)
    display: dict[str, Any] = field(default_factory=dict)
    style_id: str | None = None
    #: manual colours of single curves, ``{curve key (legend group or name): "#RRGGBB"}``; part of the look, not of the recipe (Phase 8d F2)
    curve_colors: dict[str, str] = field(default_factory=dict)
    #: the cycle gradient of a plot coloured by cycle (``core.plot_look``: ``{"map": ...}`` or ``{"start", "end"}``); part of the look
    curve_gradient: dict[str, str] = field(default_factory=dict)
    #: fixed axis ranges ``{"x": [lo, hi], "y": [lo, hi]}`` (``None`` = that end automatic); part of the look
    axis_ranges: dict[str, list[float | None]] = field(default_factory=dict)
    #: line and marker styles ``{curve key or "*": {"mode", "dash", "symbol", "width_pt", "marker_pt"}}`` (``core.plot_look``); part of the look
    curve_styles: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: the names the legend shows instead of the display names, ``{curve key: text}`` (``core.plot_look.clean_legend_names``); part of the look
    legend_names: dict[str, str] = field(default_factory=dict)
    #: manual ticks per axis ``{"x": {"every", "start", "minor", "format"}, "y": {...}}`` (``core.ticks``; only what differs from automatic); part of the look
    axis_ticks: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: the legend box ``{"x", "y", "xanchor", "yanchor", "orientation", "hidden"}`` (``core.plot_look.clean_legend_layout``): dragged
    #: position, vertical / horizontal, entries hidden from the legend (the curves stay); part of the look (2026-11-19)
    legend_layout: dict[str, Any] = field(default_factory=dict)
    #: the plot's texts (2026-11-21): ``show_title`` (plots have no title unless set), ``axis_titles``, the sample-axis ``label_mode`` and
    #: ``sample_labels`` (``core.plot_text.clean_plot_text``); part of the look
    plot_text: dict[str, Any] = field(default_factory=dict)
    #: the scale the potential axes are drawn on (``reference`` = each experiment's own, ``li`` = all against Li+/Li); spec v2
    potential_scale: str = "reference"
    provenance: dict[str, Any] = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict)  # unknown top-level fields, written back unchanged

    @property
    def experiment_ids(self) -> list[str]:
        return [e.id for e in self.experiments]


@dataclass(frozen=True)
class Issue:
    """A problem found in a spec. ``level``: "error" (the spec cannot be used as is), "warning", "info"."""

    level: str
    code: str
    path: str
    message: str


@dataclass(frozen=True)
class ParseResult:
    """Outcome of :func:`parse`. ``spec`` is None when the spec cannot be used; ``raw`` is the stored JSON as read (kept)."""

    spec: PlotSpec | None
    issues: list[Issue]
    raw: dict[str, Any] | None = None

    @property
    def ok(self) -> bool:
        return self.spec is not None and not any(i.level == "error" for i in self.issues)


# ---------------------------------------------------------------------------------------------------------- field checking


def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))


def _check_value(fd: Field, value: Any, path: str, issues: list[Issue]) -> Any:
    """Validated (and lightly normalised) ``value``; on a problem an error Issue is added and the default is returned."""
    if value is None:
        if fd.nullable:
            return None
        issues.append(Issue("error", "invalid_value", path, f"{path} must not be null"))
        return copy.deepcopy(fd.default)
    ok = True
    out = value
    if fd.type == "bool":
        ok = isinstance(value, bool)
    elif fd.type == "int":
        ok = isinstance(value, int) and not isinstance(value, bool)
        if not ok and isinstance(value, float) and value.is_integer():
            out, ok = int(value), True
    elif fd.type == "float":
        ok = _is_number(value)
        out = float(value) if ok else value
    elif fd.type == "str":
        ok = isinstance(value, str)
    elif fd.type == "enum":
        ok = isinstance(value, str) and value in (fd.choices or ())
    elif fd.type == "pair":
        ok = isinstance(value, (list, tuple)) and len(value) == 2 and all(_is_number(v) for v in value)
        out = [float(v) for v in value] if ok else value
    elif fd.type == "strlist":
        ok = isinstance(value, (list, tuple)) and all(isinstance(v, str) for v in value)
        out = [str(v) for v in value] if ok else value
    elif fd.type == "json":
        ok = isinstance(value, dict)
    if ok and fd.type in ("int", "float"):
        if fd.lo is not None and out < fd.lo:
            ok = False
        if fd.hi is not None and out > fd.hi:
            ok = False
    if not ok:
        what = (
            f"one of {list(fd.choices)}"
            if fd.choices
            else (f"{fd.type} in [{fd.lo}, {fd.hi}]" if fd.type in ("int", "float") else fd.type)
        )
        issues.append(Issue("error", "invalid_value", path, f"{path} = {value!r} is not valid (expected {what})"))
        return copy.deepcopy(fd.default)
    return out


def _check_group(
    schema: Mapping[str, Field], raw: Any, path: str, issues: list[Issue], *, keep_unknown: bool = True
) -> dict[str, Any]:
    """Validate a dict against ``schema``: missing keys take defaults, unknown keys are kept (info), bad values error."""
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        issues.append(Issue("error", "invalid_type", path, f"{path} must be an object"))
        raw = {}
    out: dict[str, Any] = {}
    for key, fd in schema.items():
        sub = f"{path}.{key}"
        if key not in raw:
            out[key] = _default_of(fd)
        elif fd.type == "group":
            out[key] = _check_group(fd.fields or {}, raw[key], sub, issues, keep_unknown=keep_unknown)
        elif fd.type == "scanmap":
            out[key] = _check_scanmap(fd, raw[key], sub, issues)
        else:
            out[key] = _check_value(fd, raw[key], sub, issues)
    for key in raw:
        if key not in schema:
            issues.append(
                Issue("info", "unknown_field", f"{path}.{key}", f"{path}.{key} is not known to this version (kept)")
            )
            if keep_unknown:
                out[key] = copy.deepcopy(raw[key])
    return out


def _check_scanmap(fd: Field, raw: Any, path: str, issues: list[Issue]) -> dict[str, Any]:
    """``{scan id: group}``: every value is validated against the group schema of ``fd``."""
    if not isinstance(raw, dict):
        issues.append(Issue("error", "invalid_type", path, f"{path} must be an object"))
        return {}
    return {str(k): _check_group(fd.fields or {}, v, f"{path}.{k}", issues) for k, v in raw.items()}


def _default_of(fd: Field) -> Any:
    if fd.type == "scanmap":
        return {}
    if fd.type == "group":
        return {k: _default_of(f) for k, f in (fd.fields or {}).items()}
    return copy.deepcopy(fd.default)


def potential_window_of(spec: PlotSpec) -> tuple[tuple[float | None, float | None] | None, str]:
    """``((low, high) or None, scale)`` of a cycling spec's potential window (None = no window)."""
    w = spec.analysis.get("potential_window") or {}
    low, high = w.get("low"), w.get("high")
    scale = str(w.get("scale") or "reference")
    if low is None and high is None:
        return None, scale
    return (None if low is None else float(low), None if high is None else float(high)), scale


def branches_of(spec: PlotSpec) -> BranchSelection:
    """The branch selection of a profile / dQ/dV spec ("Same for both" for every other kind and for a spec saved before 1123b)."""
    if spec.kind not in ("profile", "dqdv"):
        return BranchSelection()
    return selection_of(spec.analysis.get("branches"))


def default_analysis(kind: str) -> dict[str, Any]:
    """Default ``analysis`` of ``kind``."""
    return {k: _default_of(f) for k, f in ANALYSIS_FIELDS[kind].items()}


def default_display(kind: str) -> dict[str, Any]:
    """Default ``display`` of ``kind``."""
    return {k: _default_of(f) for k, f in DISPLAY_FIELDS[kind].items()}


def default_spec(kind: str, experiments: Iterable[ExperimentRef | str]) -> PlotSpec:
    """A spec of ``kind`` with every field at its default (EIS kinds follow the cycles)."""
    if kind not in KINDS:
        raise ValueError(f"Unknown plot kind {kind!r}")
    refs = tuple(e if isinstance(e, ExperimentRef) else ExperimentRef(str(e)) for e in experiments)
    return PlotSpec(
        kind=kind,
        experiments=refs,
        spectra=SpectraSpec() if kind in EIS_KINDS else None,
        analysis=default_analysis(kind),
        display=default_display(kind),
    )


# ---------------------------------------------------------------------------------------------------------- (de)serialise


def to_dict(spec: PlotSpec, *, include_title: bool = False) -> dict[str, Any]:
    """The JSON-able dict of ``spec``. ``include_title`` is False for storage (the title lives in its own column)."""
    d: dict[str, Any] = {
        "spec_version": spec.spec_version,
        "kind": spec.kind,
        "experiments": [{"id": e.id, "name": e.name} for e in spec.experiments],
        "cycles": {"mode": spec.cycles.mode, "one": spec.cycles.one, "pick": spec.cycles.pick},
        "direction": spec.direction,
        "units": {"capacity_mode": spec.capacity_mode},
        "spectra": None
        if spec.spectra is None
        else {
            "by": spec.spectra.by,
            "filter": {
                "mode": spec.spectra.filter.mode,
                "target_V": spec.spectra.filter.target_V,
                "tol_V": spec.spectra.filter.tol_V,
            },
            "select": {
                "mode": spec.spectra.select.mode,
                "one": spec.spectra.select.one,
                "pick": spec.spectra.select.pick,
            },
        },
        "analysis": copy.deepcopy(spec.analysis),
        "display": copy.deepcopy(spec.display),
        "style_id": spec.style_id,
        "potential_scale": spec.potential_scale,
        "provenance": copy.deepcopy(spec.provenance),
    }
    if spec.curve_colors:  # only when used: a spec without overrides serialises exactly as before
        d["curve_colors"] = dict(sorted(spec.curve_colors.items()))
    if spec.curve_gradient:
        d["curve_gradient"] = dict(spec.curve_gradient)
    if spec.axis_ranges:
        d["axis_ranges"] = {k: list(v) for k, v in sorted(spec.axis_ranges.items())}
    if spec.curve_styles:
        d["curve_styles"] = {k: dict(sorted(v.items())) for k, v in sorted(spec.curve_styles.items())}
    if spec.legend_names:
        d["legend_names"] = dict(sorted(spec.legend_names.items()))
    if spec.axis_ticks:
        d["axis_ticks"] = {k: dict(sorted(v.items())) for k, v in sorted(spec.axis_ticks.items())}
    if spec.legend_layout:
        d["legend_layout"] = dict(sorted(spec.legend_layout.items()))
    if spec.plot_text:
        d["plot_text"] = copy.deepcopy(dict(sorted(spec.plot_text.items())))
    if include_title:
        d["title"] = spec.title
    for key, value in spec.extra.items():
        d.setdefault(key, copy.deepcopy(value))
    return d


def to_json(spec: PlotSpec, *, include_title: bool = False) -> str:
    """Canonical JSON text (sorted keys, compact separators, UTF-8 characters kept): equal specs give equal text."""
    return json.dumps(
        to_dict(spec, include_title=include_title), sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )


def recipe_key(spec: PlotSpec) -> str:
    """Canonical text of what a spec *plots*: provenance stamps, title, experiment display names and unknown fields are left
    out, so two captures of the same view give the same key (used for the "already in a dashboard" star)."""
    d = to_dict(spec)
    for key in ("provenance", "title", "style_id", *LOOK_KEYS):
        d.pop(key, None)
    if spec.kind not in POTENTIAL_KINDS:
        d.pop("potential_scale", None)  # a plot without a potential axis does not depend on it
    d["experiments"] = [e["id"] for e in d["experiments"]]
    for key in list(d):
        if key not in _ENVELOPE_KEYS:
            d.pop(key)
    return json.dumps(d, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


# ------------------------------------------------------------------------------------------------------------- migrations

def _migrate_v1_to_v2(raw: dict[str, Any]) -> dict[str, Any]:
    """Spec v2 stores the potential scale; a v1 spec was drawn against each experiment's own reference (``reference``)."""
    raw.setdefault("potential_scale", "reference")
    return raw


#: ``SPEC_MIGRATIONS[n]`` turns a spec dict of version n into version n + 1 (pure function on a copy).
def _migrate_v2_to_v3(raw: dict[str, Any]) -> dict[str, Any]:
    """Spec v3 adds the ``rate_summary`` kind; a v2 spec of any other kind means the same thing in v3 (nothing to change)."""
    return raw


def _migrate_v3_to_v4(raw: dict[str, Any]) -> dict[str, Any]:
    """Spec v4 adds the XPS kinds and the retention reference cycle (defaults = the old behaviour): nothing to change."""
    return raw


SPEC_MIGRATIONS: dict[int, Callable[[dict[str, Any]], dict[str, Any]]] = {
    1: _migrate_v1_to_v2, 2: _migrate_v2_to_v3, 3: _migrate_v3_to_v4,
}  # fmt: skip


def migrate(raw: dict[str, Any]) -> tuple[dict[str, Any], list[Issue]]:
    """Bring a spec dict to :data:`SPEC_VERSION` (in memory). A newer or invalid version is reported, not changed."""
    issues: list[Issue] = []
    version = raw.get("spec_version")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        issues.append(
            Issue("error", "bad_version", "spec_version", f"spec_version {version!r} is not a positive integer")
        )
        return raw, issues
    if version > SPEC_VERSION:
        issues.append(
            Issue(
                "error",
                "newer_version",
                "spec_version",
                f"created by a newer Kabal (spec v{version}, this Kabal reads v{SPEC_VERSION})",
            )
        )
        return raw, issues
    out = copy.deepcopy(raw)
    while version < SPEC_VERSION:
        step = SPEC_MIGRATIONS.get(version)
        if step is None:
            issues.append(
                Issue("error", "no_migration", "spec_version", f"no migration registered from spec v{version}")
            )
            return raw, issues
        out = step(out)
        version += 1
        out["spec_version"] = version
        issues.append(Issue("info", "migrated", "spec_version", f"migrated to spec v{version}"))
    return out, issues


# ----------------------------------------------------------------------------------------------------------------- parse


def parse(text_or_dict: str | dict[str, Any] | None) -> ParseResult:
    """Parse and validate a stored spec. Never raises: problems come back as :class:`Issue` objects.

    * invalid JSON / not an object, a newer ``spec_version``, an unknown ``kind``: ``spec`` is None (``raw`` kept if parsed);
    * unknown fields are kept (``extra`` at the top level, inside the section elsewhere) with an info issue;
    * a bad value is an error issue and the field is reset to its default in the returned spec (:func:`bad_paths` lists
      them, so the UI can offer "Reset this option" and show what was reset).
    """
    issues: list[Issue] = []
    raw: Any = text_or_dict
    if isinstance(text_or_dict, str):
        try:
            raw = json.loads(text_or_dict)
        except json.JSONDecodeError as exc:
            return ParseResult(
                None,
                [
                    Issue(
                        "error",
                        "invalid_json",
                        "",
                        f"not valid JSON: {exc.msg} (line {exc.lineno}, column {exc.colno})",
                    )
                ],
            )
    if not isinstance(raw, dict):
        return ParseResult(None, [Issue("error", "invalid_type", "", "a plot spec must be a JSON object")])

    migrated, mig_issues = migrate(raw)
    issues += mig_issues
    if any(i.level == "error" for i in mig_issues):
        return ParseResult(None, issues, raw)
    raw = migrated

    kind = raw.get("kind")
    if kind not in KINDS:
        issues.append(Issue("error", "unknown_kind", "kind", f"unsupported plot type {kind!r}"))
        return ParseResult(None, issues, raw)

    experiments = _parse_experiments(raw.get("experiments"), issues)
    cycles = _parse_cycles(raw.get("cycles"), issues)
    direction = _enum(raw, "direction", DIRECTIONS, "both", issues)
    units = raw.get("units")
    capacity_mode = "nominal"
    if units is not None:
        if isinstance(units, dict):
            capacity_mode = _enum(units, "capacity_mode", CAPACITY_MODES, "nominal", issues, "units.capacity_mode")
        else:
            issues.append(Issue("error", "invalid_type", "units", "units must be an object"))

    spectra: SpectraSpec | None = None
    if kind in EIS_KINDS:
        spectra = _parse_spectra(raw.get("spectra"), issues)
    elif raw.get("spectra") is not None:
        issues.append(Issue("warning", "spectra_ignored", "spectra", f"'spectra' has no meaning for {kind} (ignored)"))

    analysis = _check_group(ANALYSIS_FIELDS[kind], raw.get("analysis"), "analysis", issues)
    display = _check_group(DISPLAY_FIELDS[kind], raw.get("display"), "display", issues)
    _cross_check(kind, analysis, display, issues, len(experiments))

    title = raw.get("title")
    if title is not None and not isinstance(title, str):
        issues.append(Issue("error", "invalid_value", "title", "title must be text"))
        title = None
    potential_scale = _enum(raw, "potential_scale", SCALES, "reference", issues)
    style_id = raw.get("style_id")
    if style_id is not None and not isinstance(style_id, str):
        issues.append(Issue("error", "invalid_value", "style_id", "style_id must be text or null"))
        style_id = None
    curve_colors = clean_overrides(raw.get("curve_colors"))
    if raw.get("curve_colors") is not None and (not isinstance(raw.get("curve_colors"), dict) or len(curve_colors) != len(raw["curve_colors"])):
        issues.append(Issue("warning", "invalid_value", "curve_colors", "some curve colours were not valid colours (ignored)"))
    curve_gradient = clean_gradient(raw.get("curve_gradient"))
    if raw.get("curve_gradient") not in (None, {}) and not curve_gradient:
        issues.append(Issue("warning", "invalid_value", "curve_gradient", "the colour gradient was not valid (ignored)"))
    axis_ranges = clean_ranges(raw.get("axis_ranges"))
    if raw.get("axis_ranges") not in (None, {}) and not axis_ranges:
        issues.append(Issue("warning", "invalid_value", "axis_ranges", "the axis ranges were not valid (ignored)"))
    curve_styles = clean_line_styles(raw.get("curve_styles"))
    if raw.get("curve_styles") not in (None, {}) and (not isinstance(raw.get("curve_styles"), dict) or len(curve_styles) != len(raw["curve_styles"])):
        issues.append(Issue("warning", "invalid_value", "curve_styles", "some line styles were not valid (ignored)"))
    legend_names = clean_legend_names(raw.get("legend_names"))
    if raw.get("legend_names") not in (None, {}) and (not isinstance(raw.get("legend_names"), dict) or len(legend_names) != len(raw["legend_names"])):
        issues.append(Issue("warning", "invalid_value", "legend_names", "some legend names were not valid text (ignored)"))
    axis_ticks = clean_ticks(raw.get("axis_ticks"))
    if raw.get("axis_ticks") not in (None, {}) and (
        not isinstance(raw.get("axis_ticks"), dict) or any(clean_ticks({a: v}) != {a: v} for a, v in raw["axis_ticks"].items())
    ):
        issues.append(Issue("warning", "invalid_value", "axis_ticks", "some tick settings were not valid (ignored)"))
    legend_layout = clean_legend_layout(raw.get("legend_layout"))
    if raw.get("legend_layout") not in (None, {}) and (
        not isinstance(raw.get("legend_layout"), dict) or set(raw["legend_layout"]) - set(legend_layout)
    ):
        issues.append(Issue("warning", "invalid_value", "legend_layout", "some legend layout settings were not valid (ignored)"))
    plot_text = clean_plot_text(raw.get("plot_text"))
    if raw.get("plot_text") not in (None, {}) and (
        not isinstance(raw.get("plot_text"), dict) or set(raw["plot_text"]) - {"show_title", "axis_titles", "label_mode", "sample_labels"}
    ):
        issues.append(Issue("warning", "invalid_value", "plot_text", "some plot texts were not valid (ignored)"))
    provenance = raw.get("provenance")
    if provenance is None:
        provenance = {}
    elif not isinstance(provenance, dict):
        issues.append(Issue("warning", "invalid_type", "provenance", "provenance must be an object (ignored)"))
        provenance = {}

    extra = {k: copy.deepcopy(v) for k, v in raw.items() if k not in _ENVELOPE_KEYS}
    for key in extra:
        issues.append(Issue("info", "unknown_field", key, f"{key} is not known to this version (kept)"))

    spec = PlotSpec(
        kind=kind,
        experiments=experiments,
        spec_version=SPEC_VERSION,
        title=title,
        cycles=cycles,
        direction=direction,
        capacity_mode=capacity_mode,
        spectra=spectra,
        analysis=analysis,
        display=display,
        style_id=style_id,
        curve_colors=curve_colors,
        curve_gradient=curve_gradient,
        axis_ranges=axis_ranges,
        curve_styles=curve_styles,
        legend_names=legend_names,
        axis_ticks=axis_ticks,
        legend_layout=legend_layout,
        plot_text=plot_text,
        potential_scale=potential_scale,
        provenance=copy.deepcopy(provenance),
        extra=extra,
    )
    return ParseResult(spec, issues, raw)


def bad_paths(result: ParseResult) -> list[str]:
    """Paths of the fields that were invalid and reset to defaults (error issues with ``invalid_value``)."""
    return [i.path for i in result.issues if i.code == "invalid_value"]


def _enum(
    src: Mapping[str, Any],
    key: str,
    choices: tuple[str, ...],
    default: str,
    issues: list[Issue],
    path: str | None = None,
) -> str:
    path = path or key
    if key not in src:
        return default
    value = src[key]
    if isinstance(value, str) and value in choices:
        return value
    issues.append(
        Issue("error", "invalid_value", path, f"{path} = {value!r} is not valid (expected one of {list(choices)})")
    )
    return default


def _parse_experiments(raw: Any, issues: list[Issue]) -> tuple[ExperimentRef, ...]:
    if not isinstance(raw, list) or not raw:
        issues.append(Issue("error", "no_experiments", "experiments", "a plot spec needs at least one experiment"))
        return ()
    refs: list[ExperimentRef] = []
    seen: set[str] = set()
    for i, item in enumerate(raw):
        if isinstance(item, str):  # tolerated shorthand
            item = {"id": item}
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item["id"].strip():
            issues.append(Issue("error", "invalid_value", f"experiments[{i}]", f"experiments[{i}] needs a text 'id'"))
            continue
        name = item.get("name", "")
        if not isinstance(name, str):
            name = ""
        if item["id"] in seen:
            issues.append(
                Issue(
                    "warning",
                    "duplicate_experiment",
                    f"experiments[{i}]",
                    f"experiment {item['id']} is listed twice (kept once)",
                )
            )
            continue
        seen.add(item["id"])
        refs.append(ExperimentRef(item["id"], name))
    if not refs:
        issues.append(
            Issue("error", "no_experiments", "experiments", "a plot spec needs at least one valid experiment")
        )
    return tuple(refs)


def _parse_cycles(raw: Any, issues: list[Issue]) -> CycleSelection:
    if raw is None:
        return CycleSelection()
    if not isinstance(raw, dict):
        issues.append(Issue("error", "invalid_type", "cycles", "cycles must be an object"))
        return CycleSelection()
    mode = _enum(raw, "mode", CYCLE_MODES, "all", issues, "cycles.mode")
    one = _check_value(_f("int", 1, lo=0), raw["one"], "cycles.one", issues) if "one" in raw else 1
    pick = raw.get("pick", "")
    if not isinstance(pick, str):
        issues.append(Issue("error", "invalid_value", "cycles.pick", "cycles.pick must be text"))
        pick = ""
    return CycleSelection(mode, one, pick)


def _parse_spectra(raw: Any, issues: list[Issue]) -> SpectraSpec:
    if raw is None:
        issues.append(Issue("info", "spectra_default", "spectra", "no spectra selection: following the cycles"))
        return SpectraSpec()
    if not isinstance(raw, dict):
        issues.append(Issue("error", "invalid_type", "spectra", "spectra must be an object"))
        return SpectraSpec()
    by = _enum(raw, "by", SPECTRA_BY, "cycles", issues, "spectra.by")
    flt_raw = raw.get("filter") or {}
    sel_raw = raw.get("select") or {}
    if not isinstance(flt_raw, dict) or not isinstance(sel_raw, dict):
        issues.append(Issue("error", "invalid_type", "spectra", "spectra.filter and spectra.select must be objects"))
        flt_raw, sel_raw = {}, {}
    mode = _enum(flt_raw, "mode", SPECTRUM_FILTER_MODES, "all", issues, "spectra.filter.mode")
    target = None
    if flt_raw.get("target_V") is not None:
        target = _check_value(_f("float", None), flt_raw["target_V"], "spectra.filter.target_V", issues)
    tol = (
        _check_value(_f("float", 0.05, lo=0.0), flt_raw["tol_V"], "spectra.filter.tol_V", issues)
        if "tol_V" in flt_raw
        else 0.05
    )
    smode = _enum(sel_raw, "mode", SPECTRUM_SELECT_MODES, "all", issues, "spectra.select.mode")
    one = _check_value(_f("int", 1, lo=1), sel_raw["one"], "spectra.select.one", issues) if "one" in sel_raw else 1
    pick = sel_raw.get("pick", "")
    if not isinstance(pick, str):
        issues.append(Issue("error", "invalid_value", "spectra.select.pick", "spectra.select.pick must be text"))
        pick = ""
    return SpectraSpec(by, SpectrumFilterSpec(mode, target, tol), SpectrumSelect(smode, one, pick))


def _cross_check(
    kind: str, analysis: dict[str, Any], display: dict[str, Any], issues: list[Issue], n_experiments: int = 1
) -> None:
    """Rules that involve several fields."""
    if display.get("color_by") == "cycle" and n_experiments != 1:
        issues.append(
            Issue("error", "invalid_value", "display.color_by", "colouring by cycle needs exactly one experiment")
        )
    drt = analysis.get("drt")
    if drt and drt.get("lambda_mode") == "manual" and not (drt.get("lam") and drt["lam"] > 0):
        issues.append(
            Issue("error", "invalid_value", "analysis.drt.lam", "a manual lambda needs a positive analysis.drt.lam")
        )
    lo, hi = display.get("tau_min"), display.get("tau_max")
    if lo is not None and hi is not None and lo >= hi:
        issues.append(
            Issue("error", "invalid_value", "display.tau_min", "display.tau_min must be smaller than display.tau_max")
        )
    win = display.get("window")
    if win and win[0] >= win[1]:
        issues.append(
            Issue("error", "invalid_value", "display.window", "display.window must be [low, high] with low < high")
        )
    proc = analysis.get("processing")
    if proc and proc.get("normalise") == "peak" and proc.get("norm_peak_two_theta") is None:
        issues.append(
            Issue(
                "error",
                "invalid_value",
                "analysis.processing.norm_peak_two_theta",
                "normalising to a peak needs analysis.processing.norm_peak_two_theta",
            )
        )
    if (
        proc
        and proc.get("smooth")
        and (proc["smooth_window"] % 2 == 0 or proc["smooth_order"] >= proc["smooth_window"])
    ):
        issues.append(
            Issue(
                "error",
                "invalid_value",
                "analysis.processing.smooth_window",
                "smoothing needs an odd window larger than the order",
            )
        )
    rng = display.get("ce_range")
    if rng and rng[0] >= rng[1]:
        issues.append(
            Issue("error", "invalid_value", "display.ce_range", "display.ce_range must be [low, high] with low < high")
        )


# --------------------------------------------------------------------------------------------------------- repair / catalog


def reset_fields(result: ParseResult, paths: Iterable[str] | None = None) -> PlotSpec | None:
    """The spec of ``result`` with the fields of ``paths`` (default: all invalid ones) at their defaults.

    :func:`parse` already returns defaults in place of invalid values, so this is the parsed spec when the structure
    was usable; it exists as the single place the UI calls for "Reset this option".
    """
    if result.spec is None:
        return None
    wanted = set(paths) if paths is not None else set(bad_paths(result))
    spec = result.spec
    if not wanted:
        return spec
    ana, dis = copy.deepcopy(spec.analysis), copy.deepcopy(spec.display)
    for path in wanted:
        head, _, rest = path.partition(".")
        target, schema = (
            (ana, ANALYSIS_FIELDS[spec.kind])
            if head == "analysis"
            else (dis, DISPLAY_FIELDS[spec.kind])
            if head == "display"
            else (None, {})
        )
        if target is None or not rest:
            continue
        _set_default(target, schema, rest.split("."))
    return replace(spec, analysis=ana, display=dis)


def _set_default(target: dict[str, Any], schema: Mapping[str, Field], parts: list[str]) -> None:
    fd = schema.get(parts[0])
    if fd is None:
        return
    if len(parts) == 1:
        target[parts[0]] = _default_of(fd)
    elif fd.type == "group" and isinstance(target.get(parts[0]), dict):
        _set_default(target[parts[0]], fd.fields or {}, parts[1:])


def validate_against(spec: PlotSpec, experiment_exists: Callable[[str], bool]) -> list[Issue]:
    """Issues that need the project: experiments that no longer exist (a warning each; an error when none is left)."""
    issues: list[Issue] = []
    missing = [e for e in spec.experiments if not experiment_exists(e.id)]
    for e in missing:
        shown = f"{e.id} ({e.name})" if e.name else e.id
        issues.append(
            Issue("warning", "missing_experiment", f"experiments.{e.id}", f"experiment {shown} no longer exists")
        )
    if missing and len(missing) == len(spec.experiments):
        issues.append(
            Issue(
                "error",
                "all_experiments_missing",
                "experiments",
                "none of the experiments of this plot exists any more",
            )
        )
    return issues


# -------------------------------------------------------------------------------------------------------------- provenance


def stamp(parts: Iterable[str]) -> str:
    """Short stable stamp of text parts (data / metadata identity): order matters, so callers sort what is a set."""
    h = hashlib.blake2b(digest_size=12)
    for p in parts:
        h.update(p.encode("utf-8", "surrogatepass"))
        h.update(b"\x00")
    return h.hexdigest()


def make_provenance(
    *,
    app_version: str,
    engine: str,
    engine_version: str,
    tracking_version: str,
    figure_builder_revision: str,
    experiment_stamps: Mapping[str, tuple[str, str]],
) -> dict[str, Any]:
    """The ``provenance`` block of a spec being saved; ``experiment_stamps`` maps id -> (data_stamp, meta_stamp)."""
    return {
        "app_version": app_version,
        "engine": engine,
        "engine_version": engine_version,
        "tracking_version": tracking_version,
        "figure_builder_revision": figure_builder_revision,
        "experiments": {eid: {"data_stamp": d, "meta_stamp": m} for eid, (d, m) in experiment_stamps.items()},
    }


@dataclass(frozen=True)
class Badge:
    """A panel badge: ``code`` (data_updated, metadata_changed, engine_changed), short text and a detail line."""

    code: str
    text: str
    detail: str


def compare_provenance(
    stored: Mapping[str, Any], current: Mapping[str, Any], spec: PlotSpec | None = None
) -> list[Badge]:
    """Badges for what changed between the stamps saved with a spec and the current ones.

    An empty ``stored`` (spec saved without provenance) gives no badge. ``app_version`` alone never gives one. Only the
    engine pieces that matter for the kind are compared when ``spec`` is given (tracking only for ``drt_tracking``,
    the EIS engine only for EIS kinds, the figure builder revision for all).
    """
    badges: list[Badge] = []
    if not stored:
        return badges
    s_exps = stored.get("experiments") or {}
    c_exps = current.get("experiments") or {}
    data_changed = [
        eid for eid, s in s_exps.items() if eid in c_exps and s.get("data_stamp") != c_exps[eid].get("data_stamp")
    ]
    meta_changed = [
        eid for eid, s in s_exps.items() if eid in c_exps and s.get("meta_stamp") != c_exps[eid].get("meta_stamp")
    ]
    if data_changed:
        badges.append(
            Badge(
                "data_updated",
                "data updated",
                "data of " + ", ".join(sorted(data_changed)) + " changed since this plot was saved",
            )
        )
    if meta_changed:
        badges.append(
            Badge(
                "metadata_changed",
                "metadata changed",
                "metadata of " + ", ".join(sorted(meta_changed)) + " changed since this plot was saved",
            )
        )

    is_eis = spec is None or spec.kind in EIS_KINDS
    shorts: list[str] = []
    details: list[str] = []
    if is_eis and (stored.get("engine"), stored.get("engine_version")) != (
        current.get("engine"),
        current.get("engine_version"),
    ):
        shorts.append(f"recomputed with engine v{current.get('engine_version')}")
        details.append(f"EIS engine v{current.get('engine_version')} (saved with v{stored.get('engine_version')})")
    if (spec is None or spec.kind == "drt_tracking") and stored.get("tracking_version") != current.get(
        "tracking_version"
    ):
        shorts.append(f"recomputed with peak tracking v{current.get('tracking_version')}")
        details.append(
            f"peak tracking v{current.get('tracking_version')} (saved with v{stored.get('tracking_version')})"
        )
    if (
        spec is not None
        and spec.kind in XRD_KINDS
        and stored.get("xrd_processing_version") != current.get("xrd_processing_version")
    ):
        shorts.append(f"recomputed with XRD processing v{current.get('xrd_processing_version')}")
        details.append(
            f"XRD processing v{current.get('xrd_processing_version')} (saved with v{stored.get('xrd_processing_version')})"
        )
    if stored.get("figure_builder_revision") != current.get("figure_builder_revision"):
        shorts.append("recomputed with a newer figure layout")
        details.append(
            f"figure layout revision {current.get('figure_builder_revision')} (saved with {stored.get('figure_builder_revision')})"
        )
    if shorts:
        badges.append(Badge("engine_changed", shorts[0], "; ".join(details)))
    return badges
