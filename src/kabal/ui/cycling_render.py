"""Shared preparation and figures of the four cycling plots (Phase 10 step 10.3).

The Compare view (Dashboard and One plot) and the dashboard panel renderer (``ui/panel_render.py``) both turn a list of
experiments plus a handful of options into the profile, dQ/dV, capacity & CE and retention figures. This module is that
one implementation: :func:`prepare_cycling_data` reads the experiments (one cached bundle per experiment, key: data SHA,
metadata SHA and every option read) and :func:`build_cycling_figure` builds the figure of one kind through the figure
cache. Extracted unchanged from ``CompareView._prepare_experiment_data`` and its figure calls; the Phase 9d.1 golden
snapshots (``tests/golden_9d1.py``) guard that the output is identical.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import pandas as pd
import plotly.graph_objects as go

from kabal.core.analysis import branch_cycles as bc
from kabal.core.analysis.dqdv import DQDVTraceData, prepare_dqdv_series
from kabal.core.analysis.efficiency import (
    CRateBlock,
    CycleSummaryRow,
    compute_cycle_summary_cached,
)
from kabal.core.analysis.memo import LRUMemo, frame_fingerprint, meta_fingerprint
from kabal.core.analysis.potential_window import CE_WINDOW_NOTE, PotentialWindow, to_data_scale, window_of
from kabal.core.analysis.profiles import ProfileTraceData, parse_cycle_spec, prepare_profile_series
from kabal.core.analysis.rate import (
    RateSelection,
    RateStep,
    RateSummaryRow,
    apply_rate_settings,
    capacity_pick,
    current_note,
    cycles_in,
    detect_rate_steps,
    excluded_summary_cycles,
    picked_cycles,
    rate_summary,
    relabel_steps,
    selected_steps,
    selection_cycles,
    step_cycles,
    steps_to_blocks,
)
from kabal.core.cycle_check import CAPPED_CYCLES, capped_cycles, default_cycle_subset
from kabal.core.linking import disambiguate_experiment_labels, format_base_experiment_label
from kabal.core.model import CYCLE_COL
from kabal.storage.catalog import CatalogManager
from kabal.ui import figure_cache
from kabal.ui.plot_style import build_dqdv_figure, build_efficiency_figure, build_profile_figure, cycle_colors_by_step

logger = logging.getLogger(__name__)

CYCLING_FIGURE_KINDS = ("profile", "dqdv", "capacity_ce", "retention")


class _NotWanted(Exception):
    """Internal: a part of the bundle that the caller did not ask for."""


@dataclass(frozen=True)
class CyclingInputs:
    """Every option the data preparation reads. ``direction`` is the view's display string (Both / Charge / Discharge)."""

    capacity_mode: str = "nominal"
    direction: str = "Discharge"
    cycle_filter: tuple[int, ...] | None = None
    delta_v_mV: float = 1.0
    smoothing_window_mV: float = 10.0
    savgol_order: int = 3
    show_peaks: bool = False
    peak_prominence: float = 0.05
    max_peaks: int = 3
    #: the retention reference: a cycle for every experiment of the plot, or 0 = each experiment's own (``ui/retention_reference``)
    reference_cycle: int = 1
    retention_basis: str = "discharge"
    #: a dashboard panel's saved reference per experiment: ``((experiment id, cycle), ...)``
    reference_cycles: tuple[tuple[str, int], ...] = ()
    #: "Skip partial first cycle" (2026-11-17): when on (the default) a partial cycle 1 is skipped by the suggested reference cycle
    skip_partial_first: bool = True
    #: What to prepare: "profile", "dqdv", "summary" (cycle summary for capacity & CE and retention). A single dashboard
    #: panel asks for the one part it plots; the Compare view prepares all three.
    parts: tuple[str, ...] = ("profile", "dqdv", "summary")
    #: Phase 12b: the chosen rate steps (``step_key``; empty = all) and the basis the keys match on (``c_rate`` / ``current``). The
    #: Cycles control as typed (spec enumeration all / first / last / one / pick, the n of One, the Pick text): for a rate series it
    #: applies within each selected step, otherwise First / Last are each experiment's own first / last cycle. Profiles and dQ/dV
    #: follow it; capacity, CE and retention show every cycle of the selected steps.
    rate_keys: tuple[str, ...] = ()
    rate_match_by: str = "current"
    #: how a current is written in the labels, notes and legends (``core.analysis.rate.CURRENT_FORMATS``)
    current_format: str = "auto"
    cycle_mode: str = "all"
    cycle_one: int = 1
    cycle_pick: str = ""
    #: 2026-12-01: Cycles = All draws at most ``DEFAULT_SHOWN_CYCLES`` cycles per experiment (profiles and dQ/dV) unless this is on
    show_all_cycles: bool = False
    #: the potential window (2026-11-19): ``(from, to)`` in volts on ``potential_window_scale`` (``reference`` / ``li``), None = all;
    #: only what happens inside it counts (capacities, CE, retention, profile and dQ/dV points), ``core.analysis.potential_window``
    potential_window: tuple[float | None, float | None] | None = None
    potential_window_scale: str = "reference"
    #: round 1123b: the cycles of each branch of the profile and dQ/dV plots ("Same for both" = the Cycles control for both branches)
    branches: bc.BranchSelection = field(default_factory=bc.BranchSelection)

    @property
    def window(self) -> PotentialWindow:
        return window_of(self.potential_window)

    @property
    def rate_selection(self) -> RateSelection:
        return RateSelection(self.rate_keys, self.cycle_mode, self.cycle_pick, one=self.cycle_one)


@dataclass(frozen=True)
class CyclingDisplay:
    """Display options of the figures (they do not change the prepared data)."""

    show_grid: bool = False
    show_ce: bool = True
    show_incomplete_cycles: bool = False
    #: the cycles hidden by "Treat cycle N as cycle 1" drawn as grey ✕ in Capacity & CE and Retention (off by default, 2026-11-19)
    show_earlier_cycles: bool = False
    ce_autoscale: bool = False
    ce_range: tuple[float, float] = (80.0, 102.0)
    #: Profile / dQ/dV of ONE experiment coloured by cycle with a colour bar (the Experiment view's look) instead of one
    #: colour per experiment (Compare).
    color_by_cycle: bool = False
    #: Phase 12b: profile / dQ/dV of ONE experiment coloured by rate step (one colour per current, a legend entry per step)
    color_by_current: bool = False
    #: Compare's colour mode (Phase 8d review round, ``ui/compare_colors.py``): ``experiment`` (the builders' own), ``current`` or
    #: ``experiment_current``; only for a comparison (not with ``color_by_cycle`` / ``color_by_current``)
    compare_color: str = "experiment"
    #: "Connect across steps" (2026-11-19): a Capacity / Retention line is drawn in one piece across the current steps instead of being cut
    #: at every step (the default); only when coloured by experiment
    connect_steps: bool = False


@dataclass
class CyclingData:
    """The prepared traces and summaries of the compared experiments, in experiment order."""

    comparison_info: list[dict[str, Any]] = field(default_factory=list)
    profile_traces: list[ProfileTraceData] = field(default_factory=list)
    dqdv_traces: list[DQDVTraceData] = field(default_factory=list)
    datasets_summary: list[tuple[str, str, list[CycleSummaryRow], list[CRateBlock]]] = field(default_factory=list)
    excluded_names: list[str] = field(default_factory=list)
    bundle_keys: list[Any] = field(default_factory=list)
    cycle_summaries: list[tuple[str, pd.DataFrame]] = field(default_factory=list)
    label_map: dict[str, str] = field(default_factory=dict)
    #: Phase 12b: the detected rate steps of each experiment (every step, before the selection)
    rate_steps: dict[str, list[RateStep]] = field(default_factory=dict)
    #: the steps of each plotted experiment after the Current selection (what the "Current: ..." footer note names)
    shown_steps: dict[str, list[RateStep]] = field(default_factory=dict)
    #: the retention reference of each experiment (``ui/retention_reference.ResolvedReference``), in experiment order
    retention_refs: list[Any] = field(default_factory=list)
    #: "Treat cycle N as cycle 1": ``{experiment display name: N - 1}`` for the renumbered experiments (the tooltips say "File cycle = cycle + k")
    cycle_shifts: dict[str, int] = field(default_factory=dict)
    #: the cycles hidden by that renumbering, as summary rows at their shown numbers (zero and below), drawn grey in Capacity & CE and
    #: Retention only: ``{experiment id: rows}``
    earlier_rows: dict[str, list[CycleSummaryRow]] = field(default_factory=dict)
    #: the format of the current labels and each experiment's electrode area (for the footer note, ``current_note_lines``)
    current_format: str = "auto"
    areas: dict[str, float | None] = field(default_factory=dict)
    #: the potential window as the plots say it ("1.00–2.00 V vs Li-In"), empty without one
    window_text: str = ""
    #: "Steps matched by current" of a comparison narrowed to some steps (a note under the plot, never in the legend)
    matched_note: str = ""
    #: round 1123b, Separate branches: "Cycle 51 has no discharge branch" for every picked cycle without that branch (profile / dQ/dV)
    branch_notes: list[str] = field(default_factory=list)
    #: round 1123c: per plot kind ("profile" / "dqdv"), the branches asked for that exist but draw nothing ("Cycle 3 · charge: no
    #: points inside the potential window 1.50–2.80 V"); Same for both too, when a potential window is set
    empty_notes: dict[str, list[str]] = field(default_factory=dict)
    #: 2026-11-30: an experiment whose cycle count is implausible draws only some of its cycles by default ("Showing 20 of 6900
    #: cycles: ..."); profile / dQ/dV only
    cap_notes: list[str] = field(default_factory=list)
    #: 2026-12-01: ``{experiment id: (cycles drawn, cycles in the selection)}`` of the experiments whose profile / dQ/dV draw a subset
    cycle_caps: dict[str, tuple[int, int]] = field(default_factory=dict)
    #: ``{experiment id: cycles in the selection}`` before that limit (the "Show all cycles" box says how many "all" is)
    cycle_totals: dict[str, int] = field(default_factory=dict)


FILE_CYCLE_MARK = "File cycle = cycle + "


def file_cycle_shift(df: pd.DataFrame | None) -> int:
    """``N - 1`` of a renumbered frame (``cycle_original`` minus ``cycle``), 0 for the file's own numbering."""
    if df is None or df.empty or "cycle_original" not in df.columns or CYCLE_COL not in df.columns:
        return 0
    m = df[CYCLE_COL] > 0
    if not m.any():
        return 0
    return int((df.loc[m, "cycle_original"] - df.loc[m, CYCLE_COL]).iloc[0])


def add_file_cycle_hint(fig: Any, shifts: dict[str, int] | int) -> None:
    """Add "File cycle = cycle + k" to the hover of the cycle traces of a renumbered experiment (idempotent; the number shown stays the
    experiment's cycle, the file's number is one addition away). ``shifts`` = ``{experiment display name: k}`` (a trace belongs to the
    name its hover text or its first customdata carries), or one ``k`` for a figure of a single experiment."""
    if fig is None or not shifts:
        return
    meta = dict(fig.layout.meta) if isinstance(fig.layout.meta, dict) else {}
    meta["file_cycle_shifts"] = {"": int(shifts)} if isinstance(shifts, int) else {str(k): int(v) for k, v in shifts.items()}
    fig.layout.meta = meta  # the exports read it: the source CSV says how the cycle numbers map to the file's
    for tr in fig.data:
        tmpl = getattr(tr, "hovertemplate", None)
        if not isinstance(tmpl, str) or "Cycle" not in tmpl or FILE_CYCLE_MARK in tmpl:
            continue
        if isinstance(shifts, int):
            k = shifts
        else:
            cd = getattr(tr, "customdata", None)
            first = str(cd[0][0]) if cd is not None and len(cd) and hasattr(cd[0], "__len__") and not isinstance(cd[0], str) else ""
            k = next((v for n, v in shifts.items() if f"<b>{n}</b>" in tmpl or n == first), 0)
        if not k:
            continue
        line = f"<br><i>{FILE_CYCLE_MARK}{k}</i>"
        tr.hovertemplate = tmpl.replace("<extra", line + "<extra", 1) if "<extra" in tmpl else tmpl + line


def experiment_timeseries(catalog: CatalogManager | None, exp_id: str, origin: int | None = None) -> pd.DataFrame | None:
    """The timeseries of an experiment: its merged dataset, else the first member that has data. Cycles are numbered by the
    experiment's stored first cycle ("Treat cycle N as cycle 1"); ``origin`` (a dashboard panel's own, ``analysis.cycle_origins``)
    replaces the stored one, applied to the file's own numbering."""
    if not catalog:
        return None
    exp = catalog.get_experiment(exp_id)
    if not exp:
        return None
    raw = origin is not None
    merged_id = exp.get("merged_dataset_id")
    df: pd.DataFrame | None = None
    if merged_id:
        df = catalog.get_timeseries(merged_id, apply_origin=not raw)
    else:
        for m in catalog.get_experiment_members(exp_id):
            ds_id = m.get("dataset_id")
            if ds_id:
                got = catalog.get_timeseries(ds_id, apply_origin=not raw)
                if got is not None and not got.empty:
                    df = got
                    break
    if raw and df is not None:
        from kabal.core.analysis.cycle_origin import renumber

        df = renumber(df, origin)
    return df


#: detected steps per (data SHA, 1C, programmed protocol): detection reads every half-cycle, the views ask for it on every redraw
_STEPS = LRUMemo(32)


def _copy_steps(steps: list[RateStep]) -> list[RateStep]:
    return [RateStep(**{**st.__dict__, "warnings": list(st.warnings)}) for st in steps]


def rate_steps_for(catalog: CatalogManager | None, exp_id: str, exp: dict[str, Any] | None, df: pd.DataFrame | None) -> list[RateStep]:
    """The rate steps of an experiment (Phase 12a/12b): detected from the measured current, labelled with the programmed current of its
    EC-Lab protocol when one was imported and with the C-rate when 1C (theoretical capacity x active mass, ``catalog.one_c_basis``) is
    known. One step for a constant-current experiment; empty without data. Never raises (a failure is logged)."""
    if df is None or df.empty:
        return []
    try:
        segments = catalog.experiment_programmed_segments(exp_id) if catalog else []
    except Exception:  # never let the steps break a plot; the cause is logged
        logger.exception("Could not read the programmed protocol of %s", exp_id)
        segments = []
    try:
        one_c = catalog.one_c_basis(exp).capacity_Ah if (catalog and exp) else None
    except Exception:  # an unreadable dictionary must not break the plots
        logger.exception("Could not resolve 1C of %s", exp_id)
        one_c = None
    key = (frame_fingerprint(df, list(df.columns)), one_c, tuple(segments))
    hit = _STEPS.peek(key)
    if hit is None:
        try:
            hit = detect_rate_steps(df, one_c_Ah=one_c, programmed=segments)
        except (ValueError, KeyError, TypeError) as e:
            logger.warning("Rate step detection failed for %s: %s", exp_id, e)
            return []
        _STEPS.put(key, hit)
    steps = _copy_steps(hit)
    # Phase 12e: the user's decisions (formation confirmed / rejected) on top of the detected suggestions; never cached with them
    try:
        settings = catalog.rate_settings(exp_id) if catalog else None
    except Exception:  # an unreadable setting never hides the steps; the cause is logged
        logger.exception("Could not read the rate settings of %s", exp_id)
        settings = None
    return apply_rate_settings(steps, settings)


@dataclass(frozen=True)
class OneCEntry:
    """What the plot options show of one experiment's 1C: its effective value and where it comes from."""

    experiment_id: str
    name: str
    one_c: Any  #: ``core.analysis.rate.OneC`` (typed 1C > dictionary > missing)
    composition: str | None
    typed_mA: float | None


def one_c_entries(catalog: CatalogManager | None, experiment_ids: list[str]) -> list[OneCEntry]:
    """The 1C of each experiment for the plot options (never raises: an experiment that cannot be read is left out, the cause is logged)."""
    if catalog is None:
        return []
    out: list[OneCEntry] = []
    for eid in experiment_ids:
        try:
            exp = catalog.get_experiment(eid)
            if not exp:
                continue
            one_c = catalog.one_c_basis(exp)
            typed = one_c.capacity_Ah * 1000.0 if one_c.source == "typed" and one_c.capacity_Ah else None
            out.append(OneCEntry(eid, format_base_experiment_label(exp, eid), one_c, exp.get("composition") or None, typed))
        except Exception:
            logger.exception("Could not resolve 1C of %s", eid)
    return out


def rate_blocks_for(catalog: CatalogManager | None, exp_id: str, exp: dict[str, Any] | None, df: pd.DataFrame | None) -> list[CRateBlock]:
    """The rate steps of an experiment as Capacity & CE blocks. Empty when the experiment has fewer than two steps (no bands then)."""
    steps = rate_steps_for(catalog, exp_id, exp, df)
    return steps_to_blocks(steps) if len(steps) >= 2 else []


def rate_summary_rows(
    catalog: CatalogManager | None,
    exp_id: str,
    exp: dict[str, Any],
    df: pd.DataFrame,
    *,
    capacity_mode: str = "nominal",
    direction: str = "discharge",
    retention_mode: str = "first_step",
    steps: list[RateStep] | None = None,
    potential_window: Any = None,
) -> tuple[list[RateStep], list[RateSummaryRow]]:
    """(every rate step, the summary rows of ``steps`` or of every step) of one experiment (Phase 12e): the capacity per step in
    ``capacity_mode`` units without the cycles the user excluded (``catalog.rate_settings``), retention by ``retention_mode``. The
    Experiment card passes the steps its Current selection shows; a dashboard panel shows every step. ``potential_window``: in the
    data's volts (``data_window``); only the charge passed inside it counts."""
    all_steps = rate_steps_for(catalog, exp_id, exp, df)
    ref_m = exp.get("active_mass_g") if exp.get("cell_role", "active") == "control" else None
    _sum_df, rows = compute_cycle_summary_cached(
        df=df,
        first_half_cycle=exp.get("first_half_cycle") or "discharge",
        mode=capacity_mode,
        active_mass_g=exp.get("active_mass_g"),
        area_cm2=exp.get("area_cm2"),
        reference_mass_g=ref_m,
        potential_window=potential_window,
    )
    try:
        settings = catalog.rate_settings(exp_id) if catalog else None
    except Exception:  # never let a stored setting break the plot; the cause is logged
        logger.exception("Could not read the rate settings of %s", exp_id)
        settings = None
    shown = all_steps if steps is None else steps
    out = rate_summary(
        shown, rows, direction=direction, exclude=excluded_summary_cycles(all_steps, settings), retention_mode=retention_mode
    )
    return all_steps, out


def current_note_lines(data: CyclingData) -> list[str]:
    """The footer note(s) of the cycling plots: the current each plotted cell ran at (``core.analysis.rate.current_note``), one line per
    cell when several are compared (``<cell> — Currents: ...``), a single bare line for one cell. Empty without steps."""
    pairs = [(eid, current_note(steps, data.current_format, data.areas.get(eid))) for eid, steps in data.shown_steps.items()]
    pairs = [(eid, text) for eid, text in pairs if text]
    if len(pairs) == 1 and len(data.shown_steps) == 1:
        return [pairs[0][1]]
    return [f"{data.label_map.get(eid, eid)} — {text}" for eid, text in pairs]


def empty_branch_note_map(
    df: pd.DataFrame, data_key: Any, cycles: list[int] | None, step_types: tuple[str, ...], by_branch: dict[str, list[int]] | None,
    window: Any, window_text: str, parts: tuple[str, ...], dq_traces: list[Any], name: str = "",
) -> dict[str, list[str]]:
    """``{"profile": [...], "dqdv": [...]}``: the notes of the branches asked for (Separate: the picks; Same for both: ``cycles`` ×
    ``step_types``) that exist in ``df`` but draw nothing: no point inside the potential window (``window``, in the frame's scale;
    ``window_text`` as shown), or, on dQ/dV, too few points for a curve (round 1123c, ``branch_cycles.empty_branch_notes``). The point
    counts are cached per frame (``data_key``) and window."""
    active = bool(getattr(window, "active", False))
    low, high = (window.low, window.high) if active else (None, None)
    counts = figure_cache.cached("branch-points", (data_key, low, high), lambda: bc.branch_points(df, low, high))
    presence = bc.branch_presence(df)
    expected = bc.expected_branches(cycles, step_types, presence, by_branch)
    text = window_text if active else ""
    out: dict[str, list[str]] = {}
    if "profile" in parts:
        out["profile"] = bc.empty_branch_notes(expected, counts, text, None, name)
    if "dqdv" in parts:
        drawn = [(int(t.cycle), str(t.direction)) for t in dq_traces if len(getattr(t, "voltage_V", ())) > 0]
        out["dqdv"] = bc.empty_branch_notes(expected, counts, text, drawn, name)
    return out


def plot_note_lines(data: CyclingData, kind: str) -> list[str]:
    """Every muted line under a cycling plot of ``kind`` (2026-11-19: notes never go in the legend): the currents
    (:func:`current_note_lines`), how the steps were matched across cells, and the potential window with, for Capacity & CE, the note
    that a CE inside a window can differ from 100 % without any real loss."""
    lines = list(current_note_lines(data))
    if data.matched_note:
        lines.append(data.matched_note)
    lines += window_note_lines(data.window_text, kind)
    if kind in ("profile", "dqdv"):
        lines += data.cap_notes
        lines += data.branch_notes
        lines += data.empty_notes.get(kind, [])
    return lines


def window_note_lines(window_text: str, kind: str) -> list[str]:
    """The potential-window lines under a plot of ``kind`` ("Capacity in 1.00–2.00 V vs Li-In", and the CE note for Capacity & CE)."""
    if not window_text:
        return []
    what = "Points" if kind in ("profile", "dqdv") else "Capacity"
    lines = [f"{what} in {window_text}"]
    if kind == "capacity_ce":
        lines.append(CE_WINDOW_NOTE)
    return lines


def window_scale_label(catalog: CatalogManager | None, experiment_ids: list[str], scale: str) -> str:
    """The scale a potential window is typed on, as the notes name it: ``Li+/Li``, the shared reference electrode, or ``reference``."""
    from kabal.core.reference_electrode import LI_SCALE, SCALE_LI

    if scale == SCALE_LI:
        return LI_SCALE
    return common_reference_electrode(catalog, experiment_ids) or "reference"


def data_window(window: PotentialWindow, exp: dict[str, Any] | None, scale: str) -> PotentialWindow:
    """An experiment's window in its data's potential: a window typed vs Li+/Li is moved by the offset of the experiment's reference
    electrode (unchanged when that offset is unknown, as the potential axis itself does)."""
    if not window.active:
        return window
    from kabal.core.reference_electrode import shift_for

    try:
        shift = shift_for(str((exp or {}).get("effective_reference_electrode") or ""), scale)
    except ValueError:
        return window
    return to_data_scale(window, shift.offset_V)


def apply_rate_selection(
    steps: list[RateStep], sel: RateSelection, cycle_filter: list[int] | None, all_cycles: list[int] | None = None
) -> tuple[list[int] | None, list[int] | None, list[RateStep]]:
    """(profile / dQ/dV cycles, capacity cycles, steps shown) of one experiment.

    A rate series (two or more steps): the Cycles control within each selected step, every cycle of the selected steps for the
    capacity plots. Otherwise the global ``cycle_filter``, except First / Last which are this experiment's own first / last cycle
    (``all_cycles``); the capacity plots are never thinned (None)."""
    if len(steps) >= 2:
        return selection_cycles(steps, sel), step_cycles(steps, sel.keys), selected_steps(steps, sel.keys)
    if sel.cycle_mode in ("first", "last") and all_cycles:
        return cycles_in(sorted(all_cycles), sel.cycle_mode), None, steps
    if sel.cycle_mode == "pick" and all_cycles and sel.pick.strip():  # the experiment's own numbers (first / last are its own)
        return picked_cycles(sel.pick, all_cycles), None, steps
    return cycle_filter, None, steps


def cycle_check_for(catalog: CatalogManager | None, exp_id: str, df: pd.DataFrame, own_cycles: list[int]) -> Any:
    """``core.cycle_check.CycleCheck`` of one experiment, cached per data fingerprint (one query per experiment and data)."""
    from kabal.core.cycle_check import check_cycle_count

    if catalog is None:
        return check_cycle_count(len(own_cycles), [])
    key = (exp_id, frame_fingerprint(df, list(df.columns)))
    return figure_cache.cached("cycle-check", key, lambda: catalog.cycle_check(exp_id, df))


def max_cycle_of(catalog: CatalogManager | None, experiment_ids: list[str]) -> tuple[int, int]:
    """(lowest, highest) cycle number over the experiments' timeseries; (1, 1) without data."""
    max_c = 1
    min_c = 1
    for eid in experiment_ids:
        df = experiment_timeseries(catalog, eid)
        if df is not None and not df.empty and CYCLE_COL in df.columns:
            c_series = df[CYCLE_COL].dropna()
            if not c_series.empty:
                max_c = max(max_c, int(c_series.max()))
                min_c = min(min_c, int(c_series.min()))
    return min(1, min_c), max(1, max_c)


def branch_selection_cycles(
    sel: bc.BranchSelection, own_cycles: list[int], steps: list[RateStep], rate_keys: tuple[str, ...] | list[str]
) -> dict[str, list[int]]:
    """``{branch: cycles}`` of one experiment in Separate mode: each pick read against its own (displayed) cycles; with a rate series
    and some steps chosen in the Current section, only the cycles of those steps."""
    within = step_cycles(steps, list(rate_keys)) if len(steps) >= 2 and rate_keys else None
    return bc.branch_cycles(sel, own_cycles, within)


def resolve_cycle_filter(mode: str, one: int, pick: str, max_cycle: int) -> tuple[int, ...] | None:
    """The cycle filter of the shared controls: ``mode`` is the spec enumeration (all / first / last / one / pick); None = every cycle
    (First / Last are resolved per experiment by :func:`apply_rate_selection`)."""
    if mode == "one":
        return (one,)
    if mode == "pick":
        if not pick:
            return None
        return tuple(parse_cycle_spec(pick, list(range(1, max_cycle + 1))))
    return None


def common_reference_electrode(catalog: CatalogManager | None, experiment_ids: list[str]) -> str:
    """The reference electrode text when all compared experiments share one, else ''."""
    if not catalog:
        return ""
    refs = {
        str(exp["effective_reference_electrode"]).strip()
        for eid in experiment_ids
        if (exp := catalog.get_experiment(eid)) and exp.get("effective_reference_electrode")
    }
    refs.discard("")
    return next(iter(refs)) if len(refs) == 1 else ""


def experiment_references(catalog: CatalogManager | None, experiment_ids: list[str]) -> dict[str, str]:
    """Each experiment's effective reference electrode ('' when none): what the Li+/Li conversion needs per experiment."""
    if not catalog:
        return {}
    out: dict[str, str] = {}
    for eid in experiment_ids:
        exp = catalog.get_experiment(eid)
        out[eid] = str((exp or {}).get("effective_reference_electrode") or "").strip()
    return out


def compare_uirevision(
    experiment_ids: list[str], cycle_mode_view: str, one: int, pick: str, direction_view: str, capacity_mode: str
) -> tuple[str, str | None]:
    """(uirevision, cycle label) exactly as the Compare view builds them (view display strings for the modes)."""
    exp_key = ",".join(sorted(experiment_ids))
    cycle_key = f"{cycle_mode_view}:{one}:{pick}"
    uirevision = f"{exp_key}|{cycle_key}|{direction_view}|{capacity_mode}"
    cycle_label = str(one) if cycle_mode_view == "One" else (pick if cycle_mode_view == "Pick..." else (cycle_mode_view.lower() if cycle_mode_view in ("First", "Last") else None))
    return uirevision, cycle_label


def prepare_cycling_data(
    catalog: CatalogManager | None,
    experiment_ids: list[str],
    inputs: CyclingInputs,
    *,
    get_timeseries: Callable[[str], pd.DataFrame | None] | None = None,
    checkpoint: Callable[[int, int], None] | None = None,
) -> CyclingData:
    """Process the timeseries of every experiment into canonical traces and cycle summaries.

    Experiments without data, or that cannot satisfy the capacity mode (specific needs a mass, areal needs an area), are
    left out of the traces and reported in ``excluded_names`` / ``comparison_info`` (``has_traces`` False).
    ``checkpoint(k, n)`` is called before experiment ``k`` of ``n`` (a Compare load, ``ui/compare_load``): it may raise to stop.
    """
    out = CyclingData()
    if not catalog:
        return out
    get_ts = get_timeseries or (lambda eid: experiment_timeseries(catalog, eid))
    selected_cycles = list(inputs.cycle_filter) if inputs.cycle_filter is not None else None

    if inputs.direction == "Discharge":
        step_types: tuple[str, ...] = ("discharge",)
    elif inputs.direction == "Charge":
        step_types = ("charge",)
    else:
        step_types = ("charge", "discharge")

    compared_exps = [e for eid in experiment_ids if (e := catalog.get_experiment(eid))]
    out.label_map = disambiguate_experiment_labels(compared_exps)
    window = inputs.window
    if window.active:
        out.window_text = window.text(window_scale_label(catalog, experiment_ids, inputs.potential_window_scale))
    if inputs.rate_keys and len(experiment_ids) > 1:  # Phase 12b: how the steps were matched across the cells (a note, not a legend title)
        out.matched_note = "Steps matched by " + ("C-rate" if inputs.rate_match_by == "c_rate" else "current")

    def _name(exp: dict[str, Any] | None, exp_id: str) -> str:
        if not exp:
            return exp_id
        if exp_id in out.label_map:
            return out.label_map[exp_id]
        return format_base_experiment_label(exp, exp_id)

    for k_exp, exp_id in enumerate(experiment_ids):
        if checkpoint is not None:
            checkpoint(k_exp, len(experiment_ids))
        exp = catalog.get_experiment(exp_id)
        if not exp:
            continue

        exp_name = _name(exp, exp_id)
        df = get_ts(exp_id)
        if df is None or df.empty:
            out.comparison_info.append({"experiment_id": exp_id, "display_name": exp_name, "has_traces": False})
            out.bundle_keys.append(("no-data", exp_id, exp_name))
            continue

        cell_role = exp.get("cell_role", "active")
        active_m = exp.get("active_mass_g")
        area_cm2 = exp.get("area_cm2")
        ref_m = exp.get("active_mass_g") if cell_role == "control" else None

        # Rule 1: exclude experiments that cannot satisfy specific or areal mode
        if inputs.capacity_mode == "specific" and not active_m and not ref_m:
            out.excluded_names.append(f"{exp_name} (missing active mass)")
            out.comparison_info.append({"experiment_id": exp_id, "display_name": exp_name, "has_traces": False})
            out.bundle_keys.append(("excluded-mass", exp_id, exp_name))
            continue
        if inputs.capacity_mode == "areal" and not area_cm2:
            out.excluded_names.append(f"{exp_name} (missing area)")
            out.comparison_info.append({"experiment_id": exp_id, "display_name": exp_name, "has_traces": False})
            out.bundle_keys.append(("excluded-area", exp_id, exp_name))
            continue

        k_shift = file_cycle_shift(df)
        if k_shift:
            out.cycle_shifts[exp_name] = k_shift
        # Phase 12b: the Current selection narrows this experiment's cycles (and its rate blocks) before anything is prepared
        all_steps = relabel_steps(rate_steps_for(catalog, exp_id, exp, df), inputs.current_format, area_cm2)
        out.rate_steps[exp_id] = all_steps
        out.areas[exp_id] = area_cm2
        out.current_format = inputs.current_format
        cyc_col = df[CYCLE_COL].dropna() if CYCLE_COL in df.columns else None
        own_cycles = sorted({int(c) for c in cyc_col if c > 0}) if cyc_col is not None else []
        exp_cycles, capacity_cycles, shown_steps = apply_rate_selection(all_steps, inputs.rate_selection, selected_cycles, own_cycles)
        out.shown_steps[exp_id] = shown_steps
        # 2026-11-30 safety net: an implausible cycle count is never drawn in full (thousands of traces froze Kabal); 2026-12-01: Cycles =
        # All draws at most DEFAULT_SHOWN_CYCLES of a plausible count too (first, last, each step's ends, evenly spaced) unless "Show all"
        pool = own_cycles if exp_cycles is None else exp_cycles
        out.cycle_totals[exp_id] = len(pool)
        if len(pool) > CAPPED_CYCLES and not inputs.branches.separate:
            check = cycle_check_for(catalog, exp_id, df, own_cycles)
            who = f"{exp_name}: " if len(experiment_ids) > 1 else ""
            if check.implausible:
                exp_cycles = capped_cycles(pool)
                out.cycle_caps[exp_id] = (len(exp_cycles), len(pool))
                out.cap_notes.append(
                    f"{who}showing {len(exp_cycles)} of {len(pool)} cycles ({check.reason}); pick cycles to see others."
                )
            elif inputs.cycle_mode == "all" and not inputs.show_all_cycles:
                exp_cycles = default_cycle_subset(pool, [(st.start_cycle, st.end_cycle) for st in shown_steps])
                out.cycle_caps[exp_id] = (len(exp_cycles), len(pool))
                out.cap_notes.append(f"{who}showing {len(exp_cycles)} of {len(pool)} cycles · Show all in the Cycles options.")
        # round 1123b: Separate branches pick the cycles of each branch (displayed numbers, within the selected rate steps); both
        # branches of every picked cycle are prepared, then only the picked branch of each cycle is kept
        by_branch: dict[str, list[int]] | None = None
        exp_step_types = step_types
        if inputs.branches.separate:
            by_branch = branch_selection_cycles(inputs.branches, own_cycles, all_steps, inputs.rate_keys)
            exp_cycles, exp_step_types = bc.union(by_branch), ("charge", "discharge")
            out.branch_notes += bc.missing_branch_notes(
                by_branch, bc.branch_presence(df), exp_name if len(experiment_ids) > 1 else ""
            )
        picked = capacity_pick(inputs.rate_selection, own_cycles)  # Pick... narrows Capacity & CE / Retention too (displayed numbers)
        exp_window = data_window(window, exp, inputs.potential_window_scale)

        # One cached bundle per experiment: its profile and dQ/dV traces and its cycle summary. A change that adds or removes
        # an experiment prepares only that one; the others come from the cache (key: data SHA, metadata SHA, every option read).
        first_dir = str(exp.get("first_half_cycle") or "discharge")
        bundle_key = (
            frame_fingerprint(df, list(df.columns)), meta_fingerprint(exp), exp_name, inputs.capacity_mode,
            tuple(exp_cycles) if exp_cycles is not None else None, exp_step_types, ref_m, inputs.delta_v_mV,
            inputs.smoothing_window_mV, inputs.savgol_order, inputs.show_peaks, inputs.peak_prominence, inputs.max_peaks,
            inputs.reference_cycle, inputs.retention_basis, first_dir, inputs.parts,
            tuple((st.start_cycle, st.end_cycle, st.label, st.role, st.no_capacity, st.low_capacity) for st in shown_steps),
            tuple(capacity_cycles) if capacity_cycles is not None else None, exp_window.key(),
        )  # fmt: skip

        def _build_bundle(
            df=df, exp=exp, exp_id=exp_id, ref_m=ref_m, active_m=active_m, area_cm2=area_cm2, first_dir=first_dir,
            selected_cycles=exp_cycles, all_steps=all_steps, shown_steps=shown_steps, capacity_cycles=capacity_cycles,
            exp_window=exp_window, step_types=exp_step_types,
        ) -> dict[str, Any]:
            p_traces: list[ProfileTraceData] = []
            dq_traces: list[DQDVTraceData] = []
            try:
                if "profile" in inputs.parts:
                    p_traces = prepare_profile_series(
                        df=df,
                        exp_metadata=exp,
                        mode=inputs.capacity_mode,
                        cycle_filter=selected_cycles,
                        step_types=step_types,
                        reference_mass_g=ref_m,
                        potential_window=exp_window,
                    )
            except (ValueError, KeyError, RuntimeError, TypeError) as e:
                logger.warning("Error preparing profiles for %s: %s", exp_id, e)
                p_traces = []
            try:
                if "dqdv" in inputs.parts:
                    dq_traces = prepare_dqdv_series(
                        df=df,
                        exp_metadata=exp,
                        mode=inputs.capacity_mode,
                        cycle_filter=selected_cycles,
                        step_types=step_types,
                        delta_V_V=inputs.delta_v_mV * 1e-3,
                        apply_smoothing=True,
                        smoothing_window_mV=inputs.smoothing_window_mV,
                        savgol_order=inputs.savgol_order,
                        find_peaks_enabled=inputs.show_peaks,
                        peak_prominence=inputs.peak_prominence,
                        max_peaks_per_trace=inputs.max_peaks,
                        reference_mass_g=ref_m,
                        potential_window=exp_window,
                    )
            except (ValueError, KeyError, RuntimeError, TypeError) as e:
                logger.warning("Error preparing dQ/dV for %s: %s", exp_id, e)
                dq_traces = []
            summary = None
            try:
                if "summary" not in inputs.parts:
                    raise _NotWanted
                sum_df, rows = compute_cycle_summary_cached(
                    df=df,
                    first_half_cycle=first_dir,
                    mode=inputs.capacity_mode,
                    active_mass_g=active_m,
                    area_cm2=area_cm2,
                    reference_mass_g=ref_m,
                    reference_cycle=inputs.reference_cycle,
                    retention_basis=inputs.retention_basis,
                    potential_window=exp_window,
                )
                if capacity_cycles is not None:  # every cycle of the selected steps: the Cycles control never thins these plots
                    keep = set(capacity_cycles)
                    rows = [r for r in rows if r.cycle in keep]
                blocks = steps_to_blocks(shown_steps) if len(all_steps) >= 2 else []
                summary = (sum_df, rows, blocks)
            except _NotWanted:
                summary = None
            except (ValueError, KeyError, RuntimeError, TypeError) as e:
                logger.warning("Error computing cycle summary for %s: %s", exp_id, e)
            return {"p": p_traces, "dq": dq_traces, "summary": summary}

        bundle = figure_cache.cached("compare-bundle", bundle_key, _build_bundle)
        p_traces, dq_traces = bundle["p"], bundle["dq"]
        if by_branch is not None:  # new lists: the cached bundle is never changed
            p_traces, dq_traces = bc.select_traces(p_traces, by_branch), bc.select_traces(dq_traces, by_branch)
        if by_branch is not None or exp_window.active:  # 1123c: a branch asked for that draws nothing gets a note
            for kind, notes in empty_branch_note_map(
                df, bundle_key[0], exp_cycles, step_types, by_branch, exp_window, out.window_text, inputs.parts, dq_traces,
                exp_name if len(experiment_ids) > 1 else "",
            ).items():  # fmt: skip
                out.empty_notes.setdefault(kind, []).extend(notes)
        out.profile_traces.extend(p_traces)
        out.dqdv_traces.extend(dq_traces)
        if bundle["summary"] is not None:
            sum_df, rows, blocks = bundle["summary"]
            # the retention of each experiment against its own reference cycle (copies: the cached rows are never changed)
            from kabal.ui.retention_reference import resolve as resolve_reference

            rows, ref = resolve_reference(
                catalog, exp_id, exp_name, rows, inputs.retention_basis, inputs.reference_cycle, dict(inputs.reference_cycles),
                inputs.skip_partial_first,
            )
            out.retention_refs.append(ref)
            if k_shift:
                from kabal.ui.cycle_numbering import earlier_rows

                out.earlier_rows[exp_id] = earlier_rows(
                    catalog, exp_id, exp, first=k_shift + 1, mode=inputs.capacity_mode, active_mass_g=active_m, area_cm2=area_cm2, reference_mass_g=ref_m,
                    basis=inputs.retention_basis, ref_cycle=ref.cycle, shown_rows=rows, potential_window=exp_window,
                )  # fmt: skip
            if picked is not None:  # after the retention reference: picking cycles never moves the 100 %
                rows = [r for r in rows if r.cycle in picked]
            out.datasets_summary.append((exp_id, exp_name, rows, blocks))
            out.cycle_summaries.append((exp_name, sum_df.copy()))
        out.bundle_keys.append(bundle_key)

        out.comparison_info.append(
            {
                "experiment_id": exp_id,
                "display_name": exp_name,
                "has_traces": bool(p_traces or dq_traces),
            }
        )
    return out


def _experiment_order(data: CyclingData, kind: str = "profile") -> tuple[list[str], dict[str, str]]:
    """The compared experiments in the order their builder gave them colours in (profile / dQ/dV: the comparison info; Capacity /
    Retention: the summaries), and their display names."""
    from_info = [(str(i.get("experiment_id", "")), str(i.get("display_name") or i.get("experiment_id", ""))) for i in data.comparison_info]
    from_summary = [(str(eid), str(name)) for eid, name, *_rest in data.datasets_summary]
    first, second = (from_summary, from_info) if kind in ("capacity_ce", "retention") else (from_info, from_summary)
    order: list[str] = []
    names: dict[str, str] = {}
    for eid, name in (*first, *second):
        if eid and eid not in order:
            order.append(eid)
        if eid:
            names.setdefault(eid, name)
    return order, names


def series_look(
    fig: go.Figure,
    kind: str,
    mode: str,
    rate_steps: dict[str, list[RateStep]],
    *,
    order: list[str],
    names: dict[str, str],
    basis: str = "current",
    connect: bool = False,
) -> go.Figure:
    """The look every view gives a cycling figure after the builder (2026-11-19: ONE place for the Experiment card, Analyze, Compare and
    the Dashboard): each curve becomes one series (an experiment, or experiment × current) the series editor can style, a capacity or
    retention line is cut at every current step (``connect``: drawn across the steps), the cycles of a profile / dQ/dV series take a
    light -> dark gradient of the series colour (review of 2026-11-14)."""
    from kabal.ui import compare_colors

    return compare_colors.recolour(fig, kind, mode, rate_steps, order=order, names=names, basis=basis, connect=connect)


def build_cycling_figure(
    kind: str,
    data: CyclingData,
    inputs: CyclingInputs,
    display: CyclingDisplay,
    *,
    reference_electrode: str,
    cycle_label: str | None,
    uirevision: str,
    is_dashboard: bool,
    cache_kind: str,
    cache_ctx: tuple[Any, ...],
    experiment_references: dict[str, str] | None = None,
) -> go.Figure:
    """The figure of ``kind`` (profile, dqdv, capacity_ce, retention) through the figure cache.

    ``cache_kind`` / ``cache_ctx`` are the figure-cache key parts besides the engine version (the caller says which view
    and every option the figure depends on); an identical request is served from the cache as a copy.
    """
    if kind not in CYCLING_FIGURE_KINDS:
        raise ValueError(f"Not a cycling plot kind: {kind!r}")

    def _build() -> go.Figure:
        fig = _make()
        if not (display.color_by_cycle or display.color_by_current):
            order, names = _experiment_order(data, kind)
            mode = display.compare_color if data.rate_steps else "experiment"
            fig = series_look(
                fig, kind, mode, data.rate_steps, order=order, names=names, basis=inputs.rate_match_by, connect=display.connect_steps,
            )
        if inputs.branches.separate and kind in ("profile", "dqdv"):
            from kabal.ui.branch_look import apply_branch_look

            fig = apply_branch_look(fig, single=display.color_by_cycle or display.color_by_current, is_dashboard=is_dashboard)
        return fig

    def _make() -> go.Figure:
        single = display.color_by_cycle or display.color_by_current
        step_colors = None
        if display.color_by_current and len(data.rate_steps) == 1:
            only = next(iter(data.rate_steps.values()))
            step_colors = cycle_colors_by_step(only) if len(only) >= 2 else None
        if kind == "profile" and single:
            return build_profile_figure(
                traces=data.profile_traces,
                is_single_exp=True,
                mode=inputs.capacity_mode,
                show_grid=display.show_grid,
                reference_electrode=reference_electrode,
                experiment_references=experiment_references,
                is_export=False,
                uirevision=uirevision,
                is_dashboard=is_dashboard,
                step_colors=step_colors,
            )
        if kind == "dqdv" and single:
            return build_dqdv_figure(
                traces=data.dqdv_traces,
                is_single_exp=True,
                mode=inputs.capacity_mode,
                show_grid=display.show_grid,
                show_peaks=inputs.show_peaks,
                reference_electrode=reference_electrode,
                experiment_references=experiment_references,
                is_export=False,
                uirevision=uirevision,
                is_dashboard=is_dashboard,
                step_colors=step_colors,
            )
        if kind == "profile":
            return build_profile_figure(
                traces=data.profile_traces,
                is_single_exp=False,
                mode=inputs.capacity_mode,
                comparison_info=data.comparison_info,
                show_grid=display.show_grid,
                reference_electrode=reference_electrode,
                experiment_references=experiment_references,
                is_export=False,
                cycle_label=cycle_label,
                uirevision=uirevision,
                is_dashboard=is_dashboard,
            )
        if kind == "dqdv":
            return build_dqdv_figure(
                traces=data.dqdv_traces,
                is_single_exp=False,
                mode=inputs.capacity_mode,
                comparison_info=data.comparison_info,
                show_grid=display.show_grid,
                show_peaks=inputs.show_peaks,
                reference_electrode=reference_electrode,
                experiment_references=experiment_references,
                is_export=False,
                cycle_label=cycle_label,
                uirevision=uirevision,
                is_dashboard=is_dashboard,
            )
        if kind == "capacity_ce":
            return build_efficiency_figure(
                datasets_summary=data.datasets_summary,
                view_type="capacity_ce",
                mode=inputs.capacity_mode,
                capacity_direction=inputs.direction,
                show_ce=display.show_ce,
                show_incomplete_cycles=display.show_incomplete_cycles,
                show_grid=display.show_grid,
                ce_autoscale=display.ce_autoscale,
                ce_range=display.ce_range,
                is_export=False,
                uirevision=uirevision,
                is_dashboard=is_dashboard,
                earlier_rows=data.earlier_rows if display.show_earlier_cycles else {},
            )
        return build_efficiency_figure(
            datasets_summary=data.datasets_summary,
            earlier_rows=data.earlier_rows if display.show_earlier_cycles else {},
            view_type="retention",
            mode=inputs.capacity_mode,
            reference_cycle=inputs.reference_cycle,
            retention_basis=inputs.retention_basis,
            show_incomplete_cycles=display.show_incomplete_cycles,
            show_grid=display.show_grid,
            is_export=False,
            uirevision=uirevision,
            is_dashboard=is_dashboard,
        )

    refs_key = tuple((r.exp_id, r.cycle, r.source, r.amber, r.high_pct, r.high_limit) for r in data.retention_refs)  # a new reference cycle draws again

    def _build_with_hint() -> go.Figure:
        fig = _build()
        add_file_cycle_hint(fig, data.cycle_shifts)
        return fig

    return figure_cache.cached(
        cache_kind,
        (
            *cache_ctx, display.compare_color, display.connect_steps, display.show_earlier_cycles, refs_key, tuple(sorted(data.cycle_shifts.items())),
            inputs.branches if kind in ("profile", "dqdv") else None,
        ),
        _build_with_hint,
    )
