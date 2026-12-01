"""Dashboard panel renderer: PlotSpec -> figure (Phase 10, ``docs/phase_10_dashboard_design.md``).

``render_spec`` turns a validated spec into a Plotly figure through the same code and caches as the Compare view
(``ui/cycling_render.py``), and ``render_record`` does the whole panel job: parse the stored spec, check the project,
render, and compare the provenance stamps for the badges. Nothing here shows UI; it returns a :class:`RenderResult` the
panel widget displays. A panel that cannot be drawn (bad spec, missing experiments, a kind not implemented yet) comes back
with ``figure=None`` and a message, never an exception.

Kinds: the four cycling kinds are implemented (step 10.3); the EIS kinds follow in steps 10.6 / 10.7 and answer with an
explicit "not available yet" message until then.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any

import plotly.graph_objects as go

from kabal.core import plotspec as ps
from kabal.core.analysis.drt_tracking import TRACKING_VERSION
from kabal.core.analysis.engine import ENGINE_NAME, ENGINE_VERSION
from kabal.core.plotspec import Badge, Issue, PlotSpec
from kabal.storage.catalog import CatalogManager
from kabal.ui import figure_cache
from kabal.ui import potential_scale as pscale
from kabal.ui.cycling_render import (
    CyclingDisplay,
    CyclingInputs,
    build_cycling_figure,
    common_reference_electrode,
    compare_uirevision,
    data_window,
    experiment_references,
    experiment_timeseries,
    max_cycle_of,
    plot_note_lines,
    prepare_cycling_data,
    rate_summary_rows,
    resolve_cycle_filter,
    window_note_lines,
    window_scale_label,
)

logger = logging.getLogger(__name__)

#: Experiment fields whose edit changes computed numbers (the "metadata changed" badge); names and notes do not.
META_STAMP_FIELDS = (
    "active_mass_g", "composite_mass_g", "characteristic_mass_g", "area_cm2",
    "theoretical_capacity_mAh_g", "nominal_capacity_mAh", "cell_role", "first_half_cycle", "reference_electrode",
)  # fmt: skip

#: Names of the plot kinds in panel titles.
KIND_LABELS = {
    "profile": "Voltage profile",
    "dqdv": "dQ/dV",
    "capacity_ce": "Capacity & CE",
    "retention": "Retention",
    "rate_summary": "Rate capability",
    "nyquist": "Nyquist",
    "bode": "Bode",
    "kk": "Lin-KK residuals",
    "drt_overlay": "DRT",
    "drt_cascade": "DRT cascade",
    "drt_heatmap": "DRT heatmap",
    "drt_tracking": "DRT peak tracking",
    "xrd_pattern": "XRD pattern",
    "xrd_compare": "XRD comparison",
    "xrd_cascade": "XRD cascade",
    "xrd_operando": "XRD operando",
    "xrd_peak_track": "XRD peak tracking",
    "xrd_diff": "XRD difference",
    "xrd_phase_evol": "XRD phase evolution",
    "xrd_window_track": "XRD peak windows",
    "xps_overlay": "XPS overlay",
    "xps_stack": "XPS stacked",
    "xps_shares": "XPS chemical states",
}
_PARTS_OF_KIND = {"profile": ("profile",), "dqdv": ("dqdv",), "capacity_ce": ("summary",), "retention": ("summary",)}
_CYCLE_MODE_VIEW = {
    "all": "All",
    "first": "First",
    "last": "Last",
    "one": "One",
    "pick": "Pick...",
}  # the strings the Compare view uses in its keys and labels
_DIRECTION_VIEW = {"both": "Both", "charge": "Charge", "discharge": "Discharge"}


@dataclass
class ComputeRequest:
    """A panel that shows nothing until a computation ran (the DRT kinds): what to compute and what it is expected to take."""

    spectrum_ids: list[str]
    kk: Any  # storage.eis_analysis.KKOptions
    drt: Any  # storage.eis_analysis.DRTOptions
    n_to_compute: int
    seconds: float  # estimate: spectra still to compute x the project's running seconds per spectrum

    @property
    def button_label(self) -> str:
        return f"Compute (≈ {max(1, round(self.seconds))} s)"


@dataclass
class RenderResult:
    """What a panel shows: the figure (or None with ``message``), notes for the footer, problems and badges."""

    kind: str
    figure: go.Figure | None = None
    message: str | None = None
    notes: list[str] = field(default_factory=list)
    #: muted lines under the figure that say what it shows, not what is wrong: the current(s) of the plotted cells (never in the plot)
    footnotes: list[str] = field(default_factory=list)
    excluded: list[str] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)
    badges: list[Badge] = field(default_factory=list)
    spec: PlotSpec | None = None
    title: str = ""  # generated from the spec (the user's title overrides it in the panel)
    subtitle: str = ""  # one line saying what is shown: cycles, direction, units / spectra
    recipe: str = ""  # HTML of the ⓘ button: how the figure was computed (methods, values, pattern version, engine / parser versions)
    compute: ComputeRequest | None = (
        None  # set when the panel waits for a computation (never started by opening a dashboard)
    )
    #: an XPS panel drawn from its saved snapshot while the samples' calibration / background / fit changed since: the panel offers Refresh
    snapshot_stale: bool = False


# --------------------------------------------------------------------------------------------------------------- titles


def _experiment_names(spec: PlotSpec, catalog: CatalogManager) -> list[str]:
    from kabal.core.linking import format_base_experiment_label

    names: list[str] = []
    for ref in spec.experiments:
        exp = catalog.get_experiment(ref.id)
        names.append(format_base_experiment_label(exp, ref.id) if exp else (ref.name or ref.id))
    return names


def auto_title(spec: PlotSpec, catalog: CatalogManager) -> str:
    """``Voltage profile · B23 · T02, B22 · ZQ6`` (names follow experiment renames; at most three, then "+ n more")."""
    if spec.kind in ps.XRD_KINDS:
        from kabal.ui import xrd_render

        return xrd_render.auto_title(spec, catalog)
    if spec.kind in ps.XPS_KINDS:
        from kabal.ui import xps_compare_render

        return xps_compare_render.auto_title(spec)
    names = _experiment_names(spec, catalog)
    shown = ", ".join(names[:3]) + (f" + {len(names) - 3} more" if len(names) > 3 else "")
    return f"{KIND_LABELS.get(spec.kind, spec.kind)} · {shown}"


def auto_subtitle(spec: PlotSpec) -> str:
    """What the selection is: cycles, direction and units (cycling kinds); the spectra selection (EIS kinds)."""
    if spec.kind in ps.XRD_KINDS:
        from kabal.ui import xrd_render

        return xrd_render.auto_subtitle(spec)
    if spec.kind in ps.XPS_KINDS:
        from kabal.ui import xps_compare_render

        return xps_compare_render.auto_subtitle(spec)
    c = spec.cycles
    cycles = "all cycles" if c.mode == "all" else f"cycle {c.one}" if c.mode == "one" else f"cycles {c.pick or 'all'}"
    if spec.kind in ps.EIS_KINDS:
        sp = spec.spectra
        if sp is None or sp.by == "cycles":
            return f"spectra of {cycles} · {spec.direction}"
        flt = sp.filter.mode.replace("_", " ")
        if sp.filter.mode == "potential_window" and sp.filter.target_V is not None:
            flt += f" {sp.filter.target_V:g} ± {sp.filter.tol_V:g} V"
        sel = (
            ""
            if sp.select.mode == "all"
            else f" · spectrum {sp.select.one}"
            if sp.select.mode == "one"
            else f" · spectra {sp.select.pick}"
        )
        return f"{flt}{sel}"
    units = {"nominal": "mAh", "specific": "mAh/g", "areal": "mAh/cm²"}[spec.capacity_mode]
    if spec.kind == "rate_summary":
        direction = "charge" if spec.direction == "charge" else "discharge"
        ret = RATE_RETENTION_TEXT.get(str(spec.analysis.get("retention_mode") or "first_step"), "")
        return f"{direction} · {units} · {ret}" if spec.display.get("show_retention", True) else f"{direction} · {units}"
    return f"{cycles} · {spec.direction} · {units}"


#: how the subtitle and the recipe name the retention of a Rate capability panel
RATE_RETENTION_TEXT = {"first_step": "retention vs first rate step", "step_first_cycle": "retention within each step"}


def _plain(v: Any) -> str:
    if isinstance(v, float):
        return f"{v:g}"
    if isinstance(v, (list, tuple)):
        return ", ".join(_plain(x) for x in v)
    return str(v)


def spec_recipe_html(spec: PlotSpec) -> str:
    """The ⓘ of a cycling / EIS / DRT panel: the selection, the analysis and display settings of its spec and the versions that drew it."""
    import html as _html

    def sect(title: str, lines: list[str]) -> str:
        items = "".join(f"<li>{_html.escape(x)}</li>" for x in lines)
        return f"<div style='font-weight:600; margin-top:4px;'>{_html.escape(title)}</div><ul style='margin:2px 0 2px 16px; padding:0;'>{items}</ul>"

    prov = spec.provenance or {}
    versions = [f"{label}: {prov[k]}" for k, label in (("app_version", "Kabal"), ("engine", "Engine"), ("engine_version", "Engine version"),
                                                      ("tracking_version", "Tracking"), ("figure_builder_revision", "Figure builder")) if prov.get(k)]  # fmt: skip
    plot_lines = [f"{KIND_LABELS.get(spec.kind, spec.kind)} · {auto_subtitle(spec)}"]
    if spec.kind in ps.POTENTIAL_KINDS:
        plot_lines.append("Potential scale: " + pscale.SCALE_LABELS.get(spec.potential_scale, spec.potential_scale))
    parts = [sect("Plot", plot_lines)]
    if spec.analysis:
        parts.append(sect("Analysis settings", [f"{k}: {_plain(v)}" for k, v in sorted(spec.analysis.items())]))
    if spec.display:
        parts.append(
            sect(
                "Display settings",
                [f"{k}: {_plain(v)}" for k, v in sorted(spec.display.items()) if not isinstance(v, dict)],
            )
        )
    if versions:
        parts.append(sect("Versions", versions))
    return (
        "<div class='kabal-dash-recipe' style='font-size:12px; color:#334155; background:#f8fafc; border:1px solid #e8edf3; border-radius:6px; padding:6px 10px;'>"
        + "".join(parts)
        + "</div>"
    )


# ------------------------------------------------------------------------------------------------------------ provenance


def _app_version() -> str:
    return str(figure_cache._APP_VERSION)


def _stored_version(dataset: dict[str, Any] | None) -> str:
    """The ``parser_version`` a dataset was imported with ('' for datasets imported before it was recorded)."""
    raw = (dataset or {}).get("header_extra_json")
    try:
        return str((json.loads(raw) or {}).get("parser_version", "")) if raw else ""
    except (ValueError, TypeError, AttributeError):
        return ""


def _stored_data_fingerprint(catalog: CatalogManager, dataset_id: str) -> str:
    """Cheap identity of the stored timeseries of a dataset: row count, time span and the sums of voltage and current.

    Any change of the stored data (a reprocess with a fixed parser, a rebuilt merge) changes it; renaming or editing
    metadata does not.
    """
    row = catalog.con.execute(
        "SELECT count(*), min(time_s), max(time_s), sum(voltage_V), sum(current_A) FROM timeseries WHERE dataset_id = ?",
        [dataset_id],
    ).fetchone()
    return "|".join(repr(v) for v in (row or ()))


def experiment_stamps(catalog: CatalogManager, experiment_ids: list[str]) -> dict[str, tuple[str, str]]:
    """``{id: (data_stamp, meta_stamp)}`` of the experiments that exist.

    ``data_stamp`` covers, per member dataset (and the merged dataset): its file hash, the parser version that produced
    the stored data and a fingerprint of the stored timeseries. A re-import or a replaced file changes the hash; a parser
    fix applied by reprocessing changes the version and the fingerprint; renaming a dataset changes nothing.
    ``meta_stamp`` covers the :data:`META_STAMP_FIELDS` of the experiment.
    """
    out: dict[str, tuple[str, str]] = {}
    for eid in experiment_ids:
        exp = catalog.get_experiment(eid)
        if not exp:
            continue
        parts: list[str] = []
        dataset_ids = [str(m.get("dataset_id")) for m in catalog.get_experiment_members(eid) if m.get("dataset_id")]
        for ds_id in sorted(dataset_ids):
            ds = catalog.get_dataset(ds_id)
            parts.append(
                f"{ds_id}:{(ds or {}).get('file_hash') or ''}:parser={_stored_version(ds)}:{_stored_data_fingerprint(catalog, ds_id)}"
            )
        merged_id = exp.get("merged_dataset_id")
        if merged_id:
            parts.append(f"merged:{merged_id}:{_stored_data_fingerprint(catalog, str(merged_id))}")
        meta = [f"{k}={exp.get(k)!r}" for k in META_STAMP_FIELDS]
        # stamps saved before schema v15 listed the old active fraction (1.0 unless migrated into the formulation): keep them matching
        meta.insert(2, "active_fraction=1.0")
        if exp.get("rate_settings_json"):  # Phase 12e: excluded cycles / formation decision change the rate numbers
            meta.append(f"rate_settings_json={exp.get('rate_settings_json')!r}")
        out[eid] = (ps.stamp(parts), ps.stamp(meta))
    return out


def current_provenance(catalog: CatalogManager, experiment_ids: list[str]) -> dict[str, Any]:
    """The provenance block describing the code and data as they are now (saved with a spec; compared when it is opened)."""
    return ps.make_provenance(
        app_version=_app_version(),
        engine=ENGINE_NAME,
        engine_version=ENGINE_VERSION,
        tracking_version=TRACKING_VERSION,
        figure_builder_revision=figure_cache.FIGURE_BUILDER_REVISION,
        experiment_stamps=experiment_stamps(catalog, experiment_ids),
    )


# -------------------------------------------------------------------------------------------------------------- rendering


def render_record(
    spec_json: str, catalog: CatalogManager, *, title: str | None = None, is_dashboard: bool = True
) -> RenderResult:
    """Parse a stored spec and render it. Never raises."""
    parsed = ps.parse(spec_json)
    if parsed.spec is None:
        kind = parsed.raw.get("kind") if isinstance(parsed.raw, dict) else None
        first = next((i for i in parsed.issues if i.level == "error"), None)
        return RenderResult(
            kind=str(kind or "?"),
            message=first.message if first else "This panel cannot be read.",
            issues=parsed.issues,
        )
    spec = parsed.spec
    if title and not spec.title:
        spec = ps.PlotSpec(**{**spec.__dict__, "title": title})
    result = render_spec(spec, catalog, is_dashboard=is_dashboard)
    result.issues = parsed.issues + result.issues
    return result


def render_spec(spec: PlotSpec, catalog: CatalogManager, *, is_dashboard: bool = True) -> RenderResult:
    """Render a validated spec on the potential scale it states (a panel looks exactly as it was saved, whatever the project default)."""
    with pscale.override(spec.potential_scale if spec.kind in ps.POTENTIAL_KINDS else None):
        return _render_spec(spec, catalog, is_dashboard=is_dashboard)


def _render_spec(spec: PlotSpec, catalog: CatalogManager, *, is_dashboard: bool = True) -> RenderResult:
    """Render a validated spec. Experiments that no longer exist are skipped with a note; with none left there is a message."""
    result = RenderResult(kind=spec.kind, spec=spec, subtitle=auto_subtitle(spec))
    try:
        if spec.kind in ps.XRD_KINDS:
            from kabal.ui import xrd_render

            xrd_render.render_xrd_spec(spec, catalog, result)
            return result
        if spec.kind in ps.XPS_KINDS:  # Phase 14f
            from kabal.ui import xps_compare_render

            xps_compare_render.render_xps_spec(spec, catalog, result)
            return result
        result.title = auto_title(spec, catalog)
        issues = ps.validate_against(spec, lambda eid: catalog.get_experiment(eid) is not None)
        result.issues += issues
        present = [e.id for e in spec.experiments if catalog.get_experiment(e.id) is not None]
        result.notes += [i.message for i in issues if i.code == "missing_experiment"]
        if not present:
            result.message = "The experiments of this plot no longer exist."
            return result
        result.badges = ps.compare_provenance(spec.provenance, current_provenance(catalog, present), spec)

        if spec.kind in ps.CYCLING_KINDS:
            _render_cycling(spec, catalog, present, is_dashboard, result)
        elif spec.kind == "rate_summary":
            _render_rate_summary(spec, catalog, present, is_dashboard, result)
        elif spec.kind in ("nyquist", "bode", "kk"):
            from kabal.ui.eis_render import (
                render_eis_spec,  # imported here: it needs panel_render's titles
            )

            render_eis_spec(spec, catalog, present, result, is_dashboard=is_dashboard)
        elif spec.kind == "drt_overlay":
            from kabal.ui.eis_render import render_drt_overlay

            render_drt_overlay(spec, catalog, present, result)
        else:
            result.message = f"The {spec.kind.replace('_', ' ')} plot is not available in dashboards yet."
        if result.figure is not None or result.compute is not None:
            result.recipe = spec_recipe_html(spec)
    except Exception as exc:
        logger.exception("Could not render a %s panel", spec.kind)
        result.figure = None
        result.message = f"This plot could not be drawn: {exc}"
        result.issues.append(Issue("error", "render_failed", "", str(exc)))
    return result


def effective_cycle_mode(spec: PlotSpec) -> tuple[str, str]:
    """(cycle mode, pick text) a spec is drawn with. A spec saved in the first Phase 12b round kept "Cycles per step" in
    ``analysis.rate.cycles_per_step``; with ``cycles.mode == "all"`` that value is the cycle mode now (one Cycles control)."""
    rate = spec.analysis.get("rate") or {}
    legacy = str(rate.get("cycles_per_step") or "all")
    if spec.cycles.mode == "all" and legacy != "all":
        return legacy, str(rate.get("pick") or "")
    return spec.cycles.mode, spec.cycles.pick


def cycling_inputs_from_spec(spec: PlotSpec, catalog: CatalogManager, experiment_ids: list[str]) -> CyclingInputs:
    """The data-preparation options of a cycling spec (only the part it plots is prepared)."""
    _min_c, max_c = max_cycle_of(catalog, experiment_ids)
    cycle_filter = resolve_cycle_filter(spec.cycles.mode, spec.cycles.one, spec.cycles.pick, max_c)
    ana = ps.default_analysis("dqdv") | (spec.analysis if spec.kind == "dqdv" else {})
    ret = ps.default_analysis("retention") | (spec.analysis if spec.kind == "retention" else {})
    rate = spec.analysis.get("rate") or {}  # Phase 12b: the saved Current selection (absent before 12b = all steps)
    mode, pick = effective_cycle_mode(spec)
    window, window_scale = ps.potential_window_of(spec)
    return CyclingInputs(
        capacity_mode=spec.capacity_mode,
        direction=_DIRECTION_VIEW[spec.direction],
        cycle_filter=cycle_filter,
        delta_v_mV=ana["delta_v_mV"],
        smoothing_window_mV=ana["smoothing_window_mV"],
        savgol_order=ana["savgol_order"],
        show_peaks=bool(spec.display.get("show_peaks", False)) if spec.kind == "dqdv" else False,
        peak_prominence=ana["peak_prominence"],
        max_peaks=ana["max_peaks"],
        reference_cycle=ret["reference_cycle"],
        retention_basis=ret["retention_basis"],
        skip_partial_first=bool(ret.get("skip_partial_first", True)),
        reference_cycles=tuple((str(k), int(v.get("cycle", 1))) for k, v in (ret.get("reference_cycles") or {}).items()),
        parts=_PARTS_OF_KIND[spec.kind],
        rate_keys=tuple(rate.get("steps") or ()),
        rate_match_by=str(rate.get("match_by") or "current"),
        current_format=str(rate.get("current_format") or "auto"),
        cycle_mode=mode,
        cycle_one=int(spec.cycles.one),
        cycle_pick=pick,
        potential_window=window,
        potential_window_scale=window_scale,
        branches=ps.branches_of(spec),  # round 1123b: a spec saved before has none ("Same for both")
        show_all_cycles=bool(spec.display.get("show_all_cycles", False)) if spec.kind in ("profile", "dqdv") else False,
    )


def cycling_display_from_spec(spec: PlotSpec) -> CyclingDisplay:
    d = ps.default_display("capacity_ce") | {k: v for k, v in spec.display.items()}
    return CyclingDisplay(
        show_grid=bool(spec.display.get("show_grid", False)),
        show_ce=bool(d["show_ce"]),
        show_incomplete_cycles=bool(d["show_incomplete_cycles"]),
        show_earlier_cycles=bool(spec.display.get("show_earlier_cycles", False)),
        connect_steps=bool(spec.display.get("connect_steps", False)),
        ce_autoscale=bool(d["ce_autoscale"]),
        ce_range=(float(d["ce_range"][0]), float(d["ce_range"][1])),
        color_by_cycle=spec.display.get("color_by") == "cycle" and len(spec.experiments) == 1,
        color_by_current=spec.display.get("color_by") == "current" and len(spec.experiments) == 1 and spec.kind in ("profile", "dqdv"),
        compare_color=_compare_color(spec),
    )


def _origin_of(origins: dict[str, Any], exp_id: str) -> int | None:
    """The first cycle a panel saved for an experiment (``{"cycle": n}`` or ``n``); ``None`` = the experiment's stored one."""
    v = origins.get(exp_id)
    v = v.get("cycle") if isinstance(v, dict) else v
    return int(v) if isinstance(v, int) and not isinstance(v, bool) and v >= 1 else None


def _compare_color(spec: PlotSpec) -> str:
    """Compare's colour mode of a cycling spec (``experiment`` unless it says ``current`` / ``experiment_current``; a one-experiment
    profile / dQ/dV coloured by current is the Experiment view's own colouring, not this)."""
    mode = spec.display.get("color_by")
    if mode not in ("current", "experiment_current"):
        return "experiment"
    if mode == "current" and len(spec.experiments) == 1 and spec.kind in ("profile", "dqdv"):
        return "experiment"
    return str(mode)


def _render_cycling(
    spec: PlotSpec, catalog: CatalogManager, ids: list[str], is_dashboard: bool, result: RenderResult
) -> None:
    inputs = cycling_inputs_from_spec(spec, catalog, ids)
    display = cycling_display_from_spec(spec)
    origins = spec.analysis.get("cycle_origins") or {}  # "Treat cycle N as cycle 1" as saved with the panel (it keeps its look)
    get_ts = (lambda eid: experiment_timeseries(catalog, eid, _origin_of(origins, eid))) if origins else None
    data = prepare_cycling_data(catalog, ids, inputs, get_timeseries=get_ts)
    result.excluded = list(data.excluded_names)
    if data.excluded_names:
        result.notes.append(f"Excluded from {spec.capacity_mode} display: " + ", ".join(data.excluded_names))
    uirevision, cycle_label = compare_uirevision(
        ids,
        _CYCLE_MODE_VIEW[spec.cycles.mode],
        spec.cycles.one,
        spec.cycles.pick,
        _DIRECTION_VIEW[spec.direction],
        spec.capacity_mode,
    )
    ref_el = common_reference_electrode(catalog, ids)
    has_data = (
        bool(data.profile_traces)
        if spec.kind == "profile"
        else bool(data.dqdv_traces)
        if spec.kind == "dqdv"
        else bool(data.datasets_summary)
    )
    if not has_data:
        result.message = "No data to plot for this selection."
        if spec.kind in ("capacity_ce", "retention"):
            result.message = "No complete cycles to summarise for this selection."
        elif spec.kind in ("profile", "dqdv") and (data.branch_notes or data.empty_notes.get(spec.kind)):  # why nothing is drawn
            result.message += " " + "; ".join([*data.branch_notes, *data.empty_notes.get(spec.kind, [])]) + "."
        return
    result.footnotes = plot_note_lines(data, spec.kind)  # currents, matched steps, potential window: under the plot, never in the legend
    if spec.kind == "retention":  # the reference cycle of each experiment; amber ones (suggested / > 110 %) also as notes
        result.footnotes += [r.text() for r in data.retention_refs]
        result.notes += [r.text() for r in data.retention_refs if r.amber or r.high_pct is not None]
    ex_refs = experiment_references(catalog, ids)
    ctx = (tuple(data.bundle_keys), ref_el, cycle_label, uirevision, inputs, display, pscale.get_scale(), tuple(sorted(ex_refs.items())))
    result.figure = build_cycling_figure(
        spec.kind, data, inputs, display,
        reference_electrode=ref_el, cycle_label=cycle_label, uirevision=uirevision, is_dashboard=is_dashboard,
        cache_kind=f"panel-{spec.kind}", cache_ctx=ctx, experiment_references=ex_refs,
    )  # fmt: skip


def _render_rate_summary(
    spec: PlotSpec, catalog: CatalogManager, ids: list[str], is_dashboard: bool, result: RenderResult
) -> None:
    """Capacity vs rate (Phase 12e): every step of each experiment's rate series, mean ± sd without the cycles the user excluded,
    retention as the spec says. An experiment that is not a rate series or cannot give the units is left out with a note."""
    from kabal.core.analysis.potential_window import window_of
    from kabal.core.analysis.rate import format_cycle_list
    from kabal.core.linking import format_base_experiment_label
    from kabal.ui.plot_style import build_rate_summary_figure

    direction = "charge" if spec.direction == "charge" else "discharge"
    retention_mode = str(spec.analysis.get("retention_mode") or "first_step")
    window_pair, window_scale = ps.potential_window_of(spec)
    window = window_of(window_pair)
    if window.active:
        result.footnotes += window_note_lines(window.text(window_scale_label(catalog, ids, window_scale)), "rate_summary")
    summaries = []
    for eid in ids:
        exp = catalog.get_experiment(eid)
        if not exp:
            continue
        name = format_base_experiment_label(exp, eid)
        _origins = spec.analysis.get("cycle_origins") or {}
        df = experiment_timeseries(catalog, eid, _origin_of(_origins, eid) if _origins else None)
        if df is None or df.empty:
            result.notes.append(f"{name}: no cycling data")
            continue
        if spec.capacity_mode == "specific" and not exp.get("active_mass_g"):
            result.excluded.append(f"{name} (missing active mass)")
            result.notes.append(f"Excluded from specific display: {name} (missing active mass)")
            continue
        if spec.capacity_mode == "areal" and not exp.get("area_cm2"):
            result.excluded.append(f"{name} (missing area)")
            result.notes.append(f"Excluded from areal display: {name} (missing area)")
            continue
        steps, rows = rate_summary_rows(
            catalog, eid, exp, df, capacity_mode=spec.capacity_mode, direction=direction, retention_mode=retention_mode,
            potential_window=data_window(window, exp, window_scale),
        )
        if len(steps) < 2:
            result.notes.append(f"{name}: not a rate series (one current)")
            continue
        left_out = sorted({c for r in rows for c in r.excluded})
        if left_out:
            word = "cycle" if len(left_out) == 1 else "cycles"
            result.notes.append(f"{name}: {word} {format_cycle_list(left_out)} excluded from the step means")
        summaries.append((eid, name, rows))
    if not summaries:
        result.message = "No rate series to summarise for this selection."
        return
    result.figure = build_rate_summary_figure(
        summaries,
        mode=spec.capacity_mode,
        direction=direction,
        show_grid=bool(spec.display.get("show_grid", False)),
        show_retention=bool(spec.display.get("show_retention", True)),
        uirevision=f"panel-rate-{'-'.join(ids)}",
        is_dashboard=is_dashboard,
        retention_mode=retention_mode,
    )
