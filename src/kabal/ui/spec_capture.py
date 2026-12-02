"""Capturing a plot's PlotSpec from a view and loading a spec back into a view (Phase 10 step 10.5).

``experiment_spec`` / ``compare_spec`` read the state of the Experiment / Compare view (the values the figure was built
with, resolved: a default is written out) and return a validated :class:`~kabal.core.plotspec.PlotSpec` with fresh
provenance stamps. ``apply_experiment`` / ``apply_compare`` do the reverse for the Edit → Update panel round trip: they put
the spec's values into the view's state and into every control that shows them, silently (no widget watchers run, so the
caller renders once).

The Experiment view can express only part of what a spec can say (it always draws CE, colours by cycle, ...).
:func:`experiment_edit_problem` says whether a spec is exactly reproducible there; when it is not, the app opens the
Compare view's One plot instead, so an edited panel never silently changes what it plots. The dQ/dV step, window and order
are the project's settings in both views (Phase 10.5b): a panel keeps its own values in the spec and shows them while it is
edited, without changing the project's.
"""

from __future__ import annotations

import logging
from typing import Any

from kabal.core import plotspec as ps
from kabal.core.linking import format_base_experiment_label
from kabal.core.plotspec import PlotSpec, to_spec_enum, to_view_enum
from kabal.storage.catalog import CatalogManager
from kabal.ui import panel_render
from kabal.ui import potential_scale as pscale

logger = logging.getLogger(__name__)

#: Cycling kinds <-> the plot-type labels of the Compare One-plot selector.
ONE_PLOT_LABEL = {"profile": "Profile", "dqdv": "dQ/dV", "capacity_ce": "Capacity & CE", "retention": "Retention"}
KIND_OF_ONE_PLOT = {v: k for k, v in ONE_PLOT_LABEL.items()}


class SpecCaptureError(Exception):
    """The current view state cannot be turned into a valid spec (the message is for the user)."""


def _scale_of(view: Any, kind: str) -> str:
    """The potential scale a captured plot states: the view's own choice for this plot, else the project default.
    A plot without a potential axis states ``reference`` (the value that does not matter)."""
    if kind not in ps.POTENTIAL_KINDS:
        return pscale.SCALE_REFERENCE
    own = view.scale_for(kind) if hasattr(view, "scale_for") else None
    return own or pscale.get_default()


def _silent(widget: Any, value: Any) -> None:
    """Show a value in a widget. A plain assignment: the browser must see it too (``discard_events`` leaves the browser's copy
    stale). The caller keeps the view's own handlers quiet meanwhile (``_updating_view_controls`` / ``_applying_spec``)."""
    if widget is None or getattr(widget, "value", object()) == value:
        return
    widget.value = value


def _apply_dqdv_settings(view: Any, analysis: dict[str, Any]) -> None:
    """Show a panel's dQ/dV step, window and order in every view as a session: never saved as the project's values."""
    view.dqdv_settings.apply_in_session(
        float(analysis.get("delta_v_mV", view.delta_v_mv)),
        float(analysis.get("smoothing_window_mV", view.smoothing_window_mv)),
        int(analysis.get("savgol_order", view.savgol_order)),
    )


def _finish(spec: PlotSpec) -> PlotSpec:
    """Validate by a JSON round trip; a problem becomes a SpecCaptureError naming the field."""
    result = ps.parse(ps.to_json(spec))
    errors = [i for i in result.issues if i.level == "error"]
    if result.spec is None or errors:
        detail = "; ".join(i.message for i in errors) or "unknown problem"
        raise SpecCaptureError(f"This plot's options cannot be saved: {detail}")
    return PlotSpec(**{**result.spec.__dict__, "title": spec.title})


def with_view_colors(spec: PlotSpec, group: str) -> PlotSpec:
    """``spec`` carrying the look the view ``group`` ("experiment" / "compare") shows for its kind: manual curve colours, cycle
    gradient and axis ranges (Phase 8d F2 and its review round).

    Every capture (the ☆, Update panel) goes through the views' ``to_plot_spec``, which calls this: the look travels with the plot into
    its dashboard panel. It is not part of the recipe (``recipe_key`` ignores it, so the ★ lookup is unchanged)."""
    from dataclasses import replace

    from kabal.ui import app_style

    return replace(spec, **app_style.view_look(group, spec.kind).spec_fields())


def load_view_colors(spec: PlotSpec, group: str) -> None:
    """The reverse of :func:`with_view_colors` (a panel opened for Edit): the view shows the panel's look for its kind."""
    from kabal.ui import app_style

    app_style.set_view_look(group, spec.kind, look_of_spec(spec))


def look_of_spec(spec: PlotSpec) -> Any:
    """The :class:`~kabal.ui.app_style.PlotLook` stored in a spec."""
    from kabal.ui.app_style import PlotLook

    return PlotLook.from_fields(spec)


def _defaults_for(kind: str) -> tuple[dict[str, Any], dict[str, Any]]:
    return ps.default_analysis(kind), ps.default_display(kind)


def _origins_map(catalog: Any, ids: list[str]) -> dict[str, dict[str, int]]:
    """``{experiment id: {"cycle": N}}`` for the experiments whose cycles are renumbered ("Treat cycle N as cycle 1"), so a panel
    keeps its numbering when the experiment's own setting changes later."""
    out: dict[str, dict[str, int]] = {}
    for eid in ids:
        try:
            first = catalog.rate_settings(eid).first_cycle if catalog else 1
        except Exception:  # an unreadable setting never blocks a panel; the cause is logged
            logger.exception("Could not read the first cycle of %s", eid)
            continue
        if first > 1:
            out[eid] = {"cycle": int(first)}
    return out


def _rate_analysis(view: Any) -> dict[str, Any]:
    """The Current section of a view as the spec's ``analysis.rate`` group (Phase 12b)."""
    return {
        "steps": [str(k) for k in getattr(view, "rate_selected_keys", [])],
        "match_by": str(getattr(view, "rate_match_by", "c_rate")),
        "current_format": str(getattr(view, "current_format", "auto")),
        "cycles_per_step": "all",  # replaced by the Cycles control (cycles.mode first / last / one / pick)
        "pick": "",
    }


def _window_analysis(view: Any) -> dict[str, Any]:
    """The view's potential window as the spec's ``analysis.potential_window`` group (2026-11-19)."""
    low = getattr(view, "potential_window_low", None)
    high = getattr(view, "potential_window_high", None)
    return {
        "low": None if low is None else float(low),
        "high": None if high is None else float(high),
        "scale": str(getattr(view, "potential_window_scale", "reference") or "reference"),
    }


def _branch_analysis(view: Any) -> dict[str, str]:
    """The view's branch selection as the spec's ``analysis.branches`` group (round 1123b)."""
    from kabal.core.analysis.branch_cycles import to_dict
    from kabal.ui.branch_look import host_branches

    return to_dict(host_branches(view))


def _apply_branches(view: Any, spec: PlotSpec) -> None:
    """Load a profile / dQ/dV spec's branch selection into a view (a spec saved before 1123b: "Same for both")."""
    if spec.kind not in ("profile", "dqdv"):
        return
    sel = ps.branches_of(spec)
    view.branch_mode, view.branch_charge, view.branch_discharge = sel.mode, sel.charge, sel.discharge
    cyc = getattr(view, "_cycling", None)
    if cyc is not None and hasattr(cyc, "sync_branches"):
        cyc.sync_branches()
    if hasattr(view, "_sync_branch_chip"):  # 1123c: the Experiment view's top-bar chip
        view._sync_branch_chip()


def _apply_window(view: Any, spec: PlotSpec) -> None:
    """Load a spec's potential window into a view (a spec saved without one: no window)."""
    window, scale = ps.potential_window_of(spec)
    view.potential_window_low, view.potential_window_high = window if window is not None else (None, None)
    view.potential_window_scale = scale
    cyc = getattr(view, "_cycling", None)
    if cyc is not None and hasattr(cyc, "window"):
        cyc.window.sync()


def _apply_rate(view: Any, spec: PlotSpec) -> None:
    """Load ``analysis.rate`` (and Colour by Current) into a view's Current state; a spec saved before 12b has the defaults."""
    rate = spec.analysis.get("rate") or {}
    view.rate_selected_keys = [str(k) for k in rate.get("steps") or []]
    view.rate_match_by = str(rate.get("match_by") or "c_rate")
    view.current_format = str(rate.get("current_format") or "auto")
    mode, pick = panel_render.effective_cycle_mode(spec)  # a first-round 12b spec kept "Cycles per step" in analysis.rate
    if mode != spec.cycles.mode:
        view.cycle_mode = to_view_enum("cycle_mode", mode)
        view.pick_cycle_spec = pick
    if spec.kind in ("profile", "dqdv") and spec.display.get("color_by") in ("cycle", "current"):
        view.rate_color_by = str(spec.display["color_by"])
    for name in ("_current_bar",):
        bar = getattr(view, name, None)
        if bar is not None:
            bar.sync_from_host()


# --------------------------------------------------------------------------------------------------------- Experiment view


def experiment_spec(view: Any, kind: str, with_provenance: bool = True) -> PlotSpec:
    """The spec of one of the Experiment view's cycling cards (``kind``: profile, dqdv, capacity_ce, retention, rate_summary).

    ``with_provenance`` False skips the data / metadata stamps (a cheap capture for the ★ lookup: they do not take part in it).
    """
    if kind == "rate_summary":
        return _rate_summary_spec(view, with_provenance)
    if kind not in ps.CYCLING_KINDS:
        raise SpecCaptureError(f"The {kind} plot cannot be added to a dashboard from here yet.")
    catalog: CatalogManager | None = view.catalog
    eid = view.active_experiment_id
    exp = catalog.get_experiment(eid) if (catalog and eid) else None
    if not exp:
        raise SpecCaptureError("Open an experiment first.")
    analysis, display = _defaults_for(kind)
    if kind == "dqdv":
        analysis.update(
            delta_v_mV=float(view.delta_v_mv),
            smoothing_window_mV=float(view.smoothing_window_mv),
            savgol_order=int(view.savgol_order),
        )
        analysis["peak_prominence"] = float(view.dqdv_peak_prominence)
        analysis["max_peaks"] = int(view.dqdv_max_peaks)
        display["show_peaks"] = bool(view.show_dqdv_peaks)
    if kind == "capacity_ce":
        display.update(
            show_ce=bool(view.show_ce), ce_autoscale=bool(view.ce_autoscale), ce_range=[float(view.ce_range_min), float(view.ce_range_max)],
            show_incomplete_cycles=bool(view.show_incomplete_cycles), show_earlier_cycles=bool(view.show_earlier_cycles),
            connect_steps=bool(getattr(view, "connect_steps", False)),
        )  # fmt: skip
    if kind == "retention":
        from kabal.ui.retention_reference import panel_map

        ret_refs = getattr(view, "_retention_refs", None) or ([view.retention_ref] if getattr(view, "retention_ref", None) else [])
        analysis.update(
            reference_cycle=int(view.retention_ref_cycle), retention_basis=str(view.retention_basis), reference_cycles=panel_map(ret_refs) if int(view.retention_ref_cycle) == 0 else {},
            skip_partial_first=bool(getattr(view, "retention_skip_partial", True)),
        )
        display["show_incomplete_cycles"] = bool(view.show_incomplete_cycles)
        display["show_earlier_cycles"] = bool(view.show_earlier_cycles)
        display["connect_steps"] = bool(getattr(view, "connect_steps", False))
    if kind in ("profile", "dqdv"):  # 2026-12-01: Cycles = All draws every cycle only with "Show all"
        display["show_all_cycles"] = bool(getattr(view, "show_all_cycles", False))
    display["show_grid"] = bool(view.show_grid)
    analysis["rate"] = _rate_analysis(view)
    analysis["cycle_origins"] = _origins_map(catalog, [eid])
    analysis["potential_window"] = _window_analysis(view)
    if kind in ("profile", "dqdv"):
        analysis["branches"] = _branch_analysis(view)
    if kind in ("profile", "dqdv"):
        # the Experiment cards colour one experiment by cycle (colour bar) or, for a rate series, by current (Phase 12b)
        display["color_by"] = "current" if (getattr(view, "rate_color_by", "cycle") == "current" and len(getattr(view, "_rate_steps", [])) >= 2) else "cycle"
    spec = PlotSpec(
        kind=kind,
        experiments=(ps.ExperimentRef(eid, format_base_experiment_label(exp, eid)),),
        cycles=ps.CycleSelection(
            to_spec_enum("cycle_mode", view.cycle_mode), int(view.current_single_cycle), str(view.pick_cycle_spec or "")
        ),
        direction=to_spec_enum("direction", view.direction_mode),
        capacity_mode=view.capacity_mode,
        analysis=analysis,
        display=display,
        provenance=panel_render.current_provenance(catalog, [eid]) if with_provenance else {},
        potential_scale=_scale_of(view, kind),
    )
    return _finish(spec)


def _rate_summary_spec(view: Any, with_provenance: bool) -> PlotSpec:
    """The Rate capability card (Phase 12e): every step of the series, the card's Direction (Both = discharge, as the card draws it),
    units and retention mode. The excluded cycles and the formation decision belong to the experiment, not to the panel."""
    catalog: CatalogManager | None = view.catalog
    eid = view.active_experiment_id
    exp = catalog.get_experiment(eid) if (catalog and eid) else None
    if not exp:
        raise SpecCaptureError("Open an experiment first.")
    if len(getattr(view, "_rate_steps", [])) < 2:
        raise SpecCaptureError("This experiment is not a rate series (it runs at one current).")
    analysis, display = _defaults_for("rate_summary")
    analysis["retention_mode"] = str(getattr(view, "rate_retention_mode", "first_step"))
    analysis["potential_window"] = _window_analysis(view)
    display["show_grid"] = bool(view.show_grid)
    spec = PlotSpec(
        kind="rate_summary",
        experiments=(ps.ExperimentRef(eid, format_base_experiment_label(exp, eid)),),
        direction="charge" if view.direction_mode == "Charge" else "discharge",
        capacity_mode=view.capacity_mode,
        analysis=analysis,
        display=display,
        provenance=panel_render.current_provenance(catalog, [eid]) if with_provenance else {},
    )
    return _finish(spec)


#: EIS kinds that have a renderer (``ui/eis_render.py``); of the DRT views only the overlay so far (step 10.7).
EIS_PLOT_KINDS = ("nyquist", "bode", "kk", "drt_overlay")


def experiment_eis_spec(view: Any, kind: str, source: str, with_provenance: bool = True) -> PlotSpec:
    """The spec of an Experiment EIS plot: the compact card (``source="card"``, spectra follow the view's Cycles and Direction)
    or a workspace tab (``source="workspace"``, the shared spectrum filter and its All / One / Pick)."""
    if kind not in EIS_PLOT_KINDS:
        raise SpecCaptureError(f"The {kind.replace('_', ' ')} plot cannot be added to a dashboard yet.")
    catalog: CatalogManager | None = view.catalog
    eid = view.active_experiment_id
    exp = catalog.get_experiment(eid) if (catalog and eid) else None
    if not exp:
        raise SpecCaptureError("Open an experiment first.")
    if not view.eis_spectra:
        raise SpecCaptureError("This experiment has no EIS spectra.")
    opts = view._kk_panel.opts
    analysis = {
        "kk": {
            "threshold_pct": float(opts.threshold_pct),
            "exclude_flagged": bool(opts.exclude_flagged),
            "exclude_mode": str(opts.exclude_mode),
            "c0_mode": str(opts.c0_mode),
            "c": float(opts.c),
            "fit_type": str(opts.fit_type),
        }
    }
    display = ps.default_display(kind)
    display["show_grid"] = bool(view.show_grid)
    if kind == "drt_overlay":
        card = view._drt_card
        if not card.evo.is_overlay:
            raise SpecCaptureError(
                "Only the DRT Overlay can be added to a dashboard yet; Cascade, Heatmap and Peak tracking follow."
            )
        try:
            d_opts = card.options()
        except ValueError as exc:
            raise SpecCaptureError(f"The DRT options are not valid: {exc}") from exc
        analysis["drt"] = {
            "method": d_opts.method,
            "lambda_mode": d_opts.lambda_mode,
            "lam": d_opts.lam,
            "same_lambda": bool(d_opts.same_lambda),
        }
        display.update(show_sensitivity=bool(card.sens_chk.value), show_peaks=bool(card.peaks_chk.value))
    if kind in ("nyquist", "bode"):
        display["normalize_area"] = bool(view.eis_normalize_area)
    if kind == "nyquist":
        display.update(
            equal_axes=bool(view.eis_equal_axes), exclude_negative_z_re=bool(view.eis_exclude_negative_z_re),
            max_z_re=None if view.eis_max_z_re is None else float(view.eis_max_z_re),
            frequency_markers={
                "mode": to_spec_enum("marker_mode", view.eis_freq_marker_mode), "custom": str(view.eis_freq_custom_list),
                "label_on": to_spec_enum("marker_label_on", view.eis_freq_label_on),
            },
        )  # fmt: skip
    if source == "workspace":
        flt = view.eis_filter
        spectra = ps.SpectraSpec(
            by="filter",
            filter=ps.SpectrumFilterSpec(to_spec_enum("spectrum_filter", flt.mode), flt.target_V, float(flt.tol_V)),
            select=ps.SpectrumSelect(to_spec_enum("spectrum_select", view.eis_spectrum_mode), int(view.eis_current_single_idx), str(view.eis_pick_spec or "")),
        )  # fmt: skip
        cycles, direction = (
            ps.CycleSelection(),
            "both",
        )  # not used by this selection: keep the recipe independent of the Cycles control
    else:
        spectra = ps.SpectraSpec(by="cycles")
        cycles = ps.CycleSelection(
            to_spec_enum("cycle_mode", view.cycle_mode), int(view.current_single_cycle), str(view.pick_cycle_spec or "")
        )
        direction = to_spec_enum("direction", view.direction_mode)
    spec = PlotSpec(
        kind=kind,
        experiments=(ps.ExperimentRef(eid, format_base_experiment_label(exp, eid)),),
        cycles=cycles,
        direction=direction,
        capacity_mode="nominal",
        spectra=spectra,
        analysis=analysis,
        display=display,
        provenance=panel_render.current_provenance(catalog, [eid]) if with_provenance else {},
        potential_scale=_scale_of(view, kind),
    )
    return _finish(spec)


def experiment_edit_problem(spec: PlotSpec) -> str | None:
    """Why the Experiment view cannot reproduce ``spec`` exactly (None when it can)."""
    if spec.kind not in ps.CYCLING_KINDS and spec.kind not in ps.RATE_KINDS:
        return f"the {spec.kind} plot is not an Experiment card"
    if len(spec.experiments) != 1:
        return "it compares several experiments"
    d = spec.display
    if spec.kind in ("profile", "dqdv") and d.get("color_by") not in ("cycle", "current"):
        return "it colours by experiment, the Experiment view colours by cycle"
    return None


def apply_experiment(view: Any, spec: PlotSpec) -> None:
    """Load a cycling spec into the Experiment view's state and controls (no rendering; the caller refreshes once)."""
    before = view._updating_view_controls
    view._updating_view_controls = True  # the controls' handlers must not render while they show the loaded state
    try:
        _apply_experiment(view, spec)
    finally:
        view._updating_view_controls = before


def _apply_experiment(view: Any, spec: PlotSpec) -> None:
    if spec.kind == "rate_summary":
        view.rate_retention_mode = str(spec.analysis.get("retention_mode") or "first_step")
        if hasattr(view, "_rate_retention_btn"):
            _silent(view._rate_retention_btn, view.RATE_RETENTION_LABELS[view.rate_retention_mode])
    view.capacity_mode = spec.capacity_mode
    view.cycle_mode = to_view_enum("cycle_mode", spec.cycles.mode)
    view.current_single_cycle = int(spec.cycles.one)
    view.pick_cycle_spec = spec.cycles.pick
    view.direction_mode = to_view_enum("direction", spec.direction)
    view.show_grid = bool(spec.display.get("show_grid", False))
    if spec.kind == "dqdv":
        _apply_dqdv_settings(view, spec.analysis)
        view.show_dqdv_peaks = bool(spec.display.get("show_peaks", False))
        view.dqdv_peak_prominence = float(spec.analysis.get("peak_prominence", view.dqdv_peak_prominence))
        view.dqdv_max_peaks = int(spec.analysis.get("max_peaks", view.dqdv_max_peaks))
    a, d = spec.analysis, spec.display
    if spec.kind in ("profile", "dqdv"):  # 2026-12-01
        view.show_all_cycles = bool(d.get("show_all_cycles", False))
    if spec.kind == "capacity_ce":
        view.show_ce = bool(d.get("show_ce", True))
        view.ce_autoscale = bool(d.get("ce_autoscale", False))
        lo, hi = d.get("ce_range", [view.ce_range_min, view.ce_range_max])
        view.ce_range_min, view.ce_range_max = float(lo), float(hi)
    if spec.kind in ("capacity_ce", "retention"):
        view.show_incomplete_cycles = bool(d.get("show_incomplete_cycles", False))
        view.show_earlier_cycles = bool(d.get("show_earlier_cycles", False))
        view.connect_steps = bool(d.get("connect_steps", False))
    if spec.kind == "retention":
        view.retention_ref_cycle = int(a.get("reference_cycle", view.retention_ref_cycle))
        view.retention_skip_partial = bool(a.get("skip_partial_first", True))
        view.retention_basis = str(a.get("retention_basis", view.retention_basis))
    _apply_rate(view, spec)
    _apply_window(view, spec)
    _apply_branches(view, spec)
    if hasattr(view, "_cycling"):
        view._cycling.sync_from_host()  # every control of the side panel shows the loaded state (nothing is reported)

    units = {"nominal": "mAh", "specific": "mAh/g", "areal": "mAh/cm²"}[spec.capacity_mode]
    for name, value in (
        ("_unit_mode_btn", units),
        ("_exp_unit_mode_btn", units),
        ("_direction_mode_btn", view.direction_mode),
        ("_exp_direction_mode_btn", view.direction_mode),
        ("_cycle_mode_btn", view.cycle_mode),
        ("_exp_cycle_mode_btn", view.cycle_mode),
        ("_pick_input", view.pick_cycle_spec),
        ("_exp_pick_input", view.pick_cycle_spec),
        ("_exp_grid_checkbox", view.show_grid),
        ("_exp_show_peaks_toggle", view.show_dqdv_peaks),
        ("_card_dqdv_peaks_toggle", view.show_dqdv_peaks),
        ("_exp_prom_slider", view.dqdv_peak_prominence),
        ("_card_dqdv_prom_slider", view.dqdv_peak_prominence),
        ("_exp_max_peaks_slider", view.dqdv_max_peaks),
        ("_card_dqdv_max_peaks_slider", view.dqdv_max_peaks),
    ):
        _silent(getattr(view, name, None), value)
    view._update_cycle_stepper_visibility()
    view._update_cycle_stepper_label()
    if hasattr(view, "_exp_stepper_box"):
        view._exp_stepper_box.visible = view.cycle_mode == "One"
    peaks_on = bool(view.show_dqdv_peaks)
    for name in (
        "_exp_prom_slider",
        "_exp_max_peaks_slider",
        "_exp_peaks_card",
        "_card_dqdv_prom_slider",
        "_card_dqdv_max_peaks_slider",
        "_card_dqdv_params_row",
    ):
        w = getattr(view, name, None)
        if w is not None:
            w.visible = peaks_on


# ------------------------------------------------------------------------------------------------------------- Compare view


def compare_spec(view: Any, kind: str, with_provenance: bool = True) -> PlotSpec:
    """The spec of one of the Compare view's cycling plots (``kind``: profile, dqdv, capacity_ce, retention)."""
    if kind not in ps.CYCLING_KINDS:
        raise SpecCaptureError(f"The {kind} plot cannot be added to a dashboard from here yet.")
    catalog: CatalogManager | None = view.catalog
    ids = list(view.selected_experiment_ids)
    refs: list[ps.ExperimentRef] = []
    for eid in ids:
        exp = catalog.get_experiment(eid) if catalog else None
        if exp:
            refs.append(ps.ExperimentRef(eid, view._format_experiment_name(exp, eid)))
    if not refs:
        raise SpecCaptureError("Select at least one experiment to compare first.")
    analysis, display = _defaults_for(kind)
    if kind == "dqdv":
        analysis.update(
            delta_v_mV=float(view.delta_v_mv), smoothing_window_mV=float(view.smoothing_window_mv), savgol_order=int(view.savgol_order),
            peak_prominence=float(view.peak_prominence), max_peaks=int(view.dqdv_max_peaks),
        )  # fmt: skip
        display["show_peaks"] = bool(view.show_dqdv_peaks)
    if kind == "capacity_ce":
        display.update(
            show_ce=bool(view.show_ce), ce_autoscale=bool(view.ce_autoscale), ce_range=[float(view.ce_range_min), float(view.ce_range_max)],
            show_incomplete_cycles=bool(view.show_incomplete_cycles), show_earlier_cycles=bool(view.show_earlier_cycles),
            connect_steps=bool(getattr(view, "connect_steps", False)),
        )  # fmt: skip
    if kind == "retention":
        from kabal.ui.retention_reference import panel_map

        ret_refs = getattr(view, "_retention_refs", None) or ([view.retention_ref] if getattr(view, "retention_ref", None) else [])
        analysis.update(
            reference_cycle=int(view.retention_ref_cycle), retention_basis=str(view.retention_basis), reference_cycles=panel_map(ret_refs) if int(view.retention_ref_cycle) == 0 else {},
            skip_partial_first=bool(getattr(view, "retention_skip_partial", True)),
        )
        display["show_incomplete_cycles"] = bool(view.show_incomplete_cycles)
        display["show_earlier_cycles"] = bool(view.show_earlier_cycles)
        display["connect_steps"] = bool(getattr(view, "connect_steps", False))
    if kind in ("profile", "dqdv"):  # 2026-12-01: Cycles = All draws every cycle only with "Show all"
        display["show_all_cycles"] = bool(getattr(view, "show_all_cycles", False))
    display["show_grid"] = bool(view.show_grid)
    analysis["cycle_origins"] = _origins_map(catalog, [r.id for r in refs])
    display["color_by"] = str(getattr(view, "compare_color_by", "experiment") or "experiment")  # Compare's colour mode (review round)
    analysis["rate"] = _rate_analysis(view)
    analysis["potential_window"] = _window_analysis(view)
    if kind in ("profile", "dqdv"):
        analysis["branches"] = _branch_analysis(view)
    spec = PlotSpec(
        kind=kind,
        experiments=tuple(refs),
        cycles=ps.CycleSelection(
            to_spec_enum("cycle_mode", view.cycle_mode), int(view.current_single_cycle), str(view.pick_cycle_spec or "")
        ),
        direction=to_spec_enum("direction", view.direction_mode),
        capacity_mode=view.capacity_mode,
        analysis=analysis,
        display=display,
        provenance=panel_render.current_provenance(catalog, [r.id for r in refs]) if with_provenance else {},
        potential_scale=_scale_of(view, kind),
    )
    return _finish(spec)


def apply_compare(view: Any, spec: PlotSpec) -> list[str]:
    """Load a cycling spec into the Compare view as a One plot (no rendering). Returns notes about what Compare cannot show."""
    before = view._applying_spec
    view._applying_spec = True  # the controls' handlers must not render while they show the loaded state
    try:
        return _apply_compare(view, spec)
    finally:
        view._applying_spec = before


def _apply_compare(view: Any, spec: PlotSpec) -> list[str]:
    notes: list[str] = []
    if spec.display.get("color_by") == "cycle":
        notes.append("This plot was coloured by cycle; Compare colours by experiment.")
    view.capacity_mode = spec.capacity_mode
    view.cycle_mode = to_view_enum("cycle_mode", spec.cycles.mode)
    view.current_single_cycle = int(spec.cycles.one)
    view.pick_cycle_spec = spec.cycles.pick
    view.direction_mode = to_view_enum("direction", spec.direction)
    view.show_grid = bool(spec.display.get("show_grid", False))
    a, d = spec.analysis, spec.display
    if spec.kind in ("profile", "dqdv"):  # 2026-12-01
        view.show_all_cycles = bool(d.get("show_all_cycles", False))
    if spec.kind == "dqdv":
        _apply_dqdv_settings(view, a)
        view.peak_prominence = float(a.get("peak_prominence", view.peak_prominence))
        view.dqdv_max_peaks = int(a.get("max_peaks", view.dqdv_max_peaks))
        view.show_dqdv_peaks = bool(d.get("show_peaks", False))
    if spec.kind == "capacity_ce":
        view.show_ce = bool(d.get("show_ce", True))
        view.ce_autoscale = bool(d.get("ce_autoscale", False))
        lo, hi = d.get("ce_range", [view.ce_range_min, view.ce_range_max])
        view.ce_range_min, view.ce_range_max = float(lo), float(hi)
    if spec.kind in ("capacity_ce", "retention"):
        view.show_incomplete_cycles = bool(d.get("show_incomplete_cycles", False))
        view.show_earlier_cycles = bool(d.get("show_earlier_cycles", False))
        view.connect_steps = bool(d.get("connect_steps", False))
    if spec.kind == "retention":
        view.retention_ref_cycle = int(a.get("reference_cycle", view.retention_ref_cycle))
        view.retention_skip_partial = bool(a.get("skip_partial_first", True))
        view.retention_basis = str(a.get("retention_basis", view.retention_basis))
    mode = spec.display.get("color_by")
    if spec.kind in ("profile", "dqdv") and len(spec.experiments) == 1 and mode == "current":
        notes.append("This plot was coloured by current in the Experiment view; Compare shows it coloured by current too.")
    view.compare_color_by = mode if mode in ("experiment", "current", "experiment_current") else "experiment"
    btn = getattr(view, "_color_by_btn", None)
    if btn is not None:
        from kabal.ui.compare_colors import MODE_LABELS

        _silent(btn, MODE_LABELS[view.compare_color_by])
    _apply_rate(view, spec)
    _apply_window(view, spec)
    _apply_branches(view, spec)
    view.rate_color_by = "cycle"
    if hasattr(view, "_cycling"):
        view._cycling.current.sync_from_host()

    units = {"nominal": "mAh", "specific": "mAh/g", "areal": "mAh/cm²"}[spec.capacity_mode]
    for name, value in (
        ("_cycle_mode_btn", view.cycle_mode),
        ("_one_cycle_mode_btn", view.cycle_mode),
        ("_pick_input", view.pick_cycle_spec),
        ("_one_pick_input", view.pick_cycle_spec),
        ("_direction_mode_btn", view.direction_mode),
        ("_one_direction_mode_btn", view.direction_mode),
        ("_one_cap_direction_btn", view.direction_mode),
        ("_unit_mode_btn", units),
        ("_one_unit_mode_btn", units),
        ("_one_cap_unit_btn", units),
        ("_adv_window_input", view.smoothing_window_mv),
        ("_adv_order_input", view.savgol_order),
        ("_adv_delta_v_input", view.delta_v_mv),
        ("_adv_show_peaks_check", view.show_dqdv_peaks),
        ("_adv_peak_prom_input", view.peak_prominence),
        ("_adv_max_peaks_input", view.dqdv_max_peaks),
        ("_adv_show_ce_check", view.show_ce),
        ("_adv_ce_autoscale_check", view.ce_autoscale),
        ("_adv_ce_min_input", view.ce_range_min),
        ("_adv_ce_max_input", view.ce_range_max),
        ("_adv_show_incomplete_check", view.show_incomplete_cycles),
        ("_adv_ret_incomplete_check", view.show_incomplete_cycles),
        ("_adv_show_earlier_check", view.show_earlier_cycles),
        ("_adv_ret_earlier_check", view.show_earlier_cycles),
        ("_adv_ret_ref_input", view.retention_ref_cycle),
        ("_adv_ret_basis_select", view.retention_basis),
        ("_adv_show_grid_check", view.show_grid),
    ):
        _silent(getattr(view, name, None), value)
    view._update_cycle_stepper_visibility()
    view._update_cycle_stepper_label()
    return notes
