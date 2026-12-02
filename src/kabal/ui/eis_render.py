"""EIS panels of the Dashboard: Nyquist, Bode and Lin-KK from a PlotSpec (Phase 10 step 10.6).

``render_eis_spec`` selects the spectra the spec asks for, runs Lin-KK on read through the same
:class:`~kabal.storage.eis_analysis.EISAnalysisService` as the views (its caches are shared, so a panel identical to what the
user just looked at costs almost nothing) and builds the figure with the same builders as the Experiment card and the EIS
workspace tabs. Nothing here shows UI.

Two selection mechanisms exist in the spec (``spectra.by``):

* ``filter``: the workspace's rule — the spectrum filter first, then All / One / Pick from the filtered list (1-based).
* ``cycles``: the compact Experiment card's rule (``eis_select.card_spectra``) — the spectra adjacent to the selected cycles in
  the selected direction.  The Compare view picks spectra by a different rule (by the cycle number of each spectrum, with the
  first spectrum as a fallback); a panel captured from Compare is therefore not offered yet (open question in
  ``docs/overnight_report_2026-10-25.md``), and ``cycles`` here always means the card's rule.
"""

from __future__ import annotations

import logging
from typing import Any

import plotly.graph_objects as go

from kabal.core import plotspec as ps
from kabal.core.analysis.eis_select import (
    SpectrumFilter,
    card_spectra,
    filter_spectra,
    select_from_filtered,
)
from kabal.core.linking import extract_filename_metadata, format_base_experiment_label
from kabal.core.plotspec import PlotSpec
from kabal.storage.catalog import CatalogManager
from kabal.storage.eis_analysis import DRTOptions, EISAnalysisService, KKOptions
from kabal.ui.eis_analysis_plots import NOT_FOUND_NOTE, build_drt_figure, build_kk_figure
from kabal.ui.eis_labels import absolute_spectrum_start_times, experiment_eis_labels
from kabal.ui.panel_render import ComputeRequest
from kabal.ui.plot_style import OKABE_ITO_PALETTE, build_bode_figure, build_nyquist_figure

logger = logging.getLogger(__name__)

_DIRECTION_VIEW = {"both": "Both", "charge": "Charge", "discharge": "Discharge"}


def kk_options_of(spec: PlotSpec) -> KKOptions:
    """The Lin-KK options stored in the spec (``analysis.kk``)."""
    kk = ps.default_analysis(spec.kind).get("kk", {}) | dict(spec.analysis.get("kk", {}))
    return KKOptions(
        fit_type=str(kk["fit_type"]), c=float(kk["c"]), c0_mode=str(kk["c0_mode"]),
        threshold_pct=float(kk["threshold_pct"]), exclude_flagged=bool(kk["exclude_flagged"]),
        exclude_mode=str(kk.get("exclude_mode") or "ends"),
    )  # fmt: skip


def select_spectra(
    spec: PlotSpec, specs: list[Any], labels: dict[str, str], cycle_filter: list[int] | None
) -> list[Any]:
    """The spectra of one experiment that the spec asks for (see the module doc for the two rules)."""
    sp = spec.spectra or ps.SpectraSpec()
    if sp.by == "filter":
        flt = SpectrumFilter(
            mode=ps.to_view_enum("spectrum_filter", sp.filter.mode), target_V=sp.filter.target_V, tol_V=float(sp.filter.tol_V)
        )  # fmt: skip
        mode = ps.to_view_enum("spectrum_select", sp.select.mode)
        return select_from_filtered(filter_spectra(specs, labels, flt), mode, int(sp.select.one), sp.select.pick)
    return card_spectra(specs, labels, cycle_filter, _DIRECTION_VIEW[spec.direction])


def _marker_view(table: str, value: str) -> str:
    return ps.to_view_enum(table, value)


def build_spectra_data(
    spec: PlotSpec, catalog: CatalogManager, ids: list[str], service: EISAnalysisService, cycle_filter: list[int] | None
) -> tuple[list[dict[str, Any]], int]:
    """The ``spectra_data`` items of the EIS builders (labels like the Experiment view, one colour per experiment when several)
    and the number of experiments that have spectra."""
    items: list[dict[str, Any]] = []
    n_with = 0
    for idx, eid in enumerate(ids):
        exp = catalog.get_experiment(eid)
        all_specs = catalog.get_experiment_eis_spectra(eid) if exp else []
        if not exp or not all_specs:
            continue
        n_with += 1
        labels = experiment_eis_labels(catalog, exp, all_specs)
        starts = absolute_spectrum_start_times(
            catalog, exp, all_specs, exp.get("members") or catalog.get_experiment_members(eid)
        )
        chosen = select_spectra(spec, all_specs, labels, cycle_filter)
        has_zero_idx = any(sp.spectrum_index == 0 for sp in all_specs)
        datasets: dict[str, Any] = {}
        name = format_base_experiment_label(exp, eid)
        for s in chosen:
            df_pts = service.points(s.spectrum_id)
            if df_pts is None or df_pts.empty:
                continue
            if s.dataset_id not in datasets:
                datasets[s.dataset_id] = catalog.get_dataset(s.dataset_id)
            ds = datasets[s.dataset_id]
            step_str = ""
            if ds and ds.get("source_filename"):
                fn_meta = extract_filename_metadata(ds["source_filename"])
                if fn_meta.get("sequence_index") is not None:
                    step_str = f"{fn_meta['sequence_index']:02d}"
            disp_idx = (s.spectrum_index + 1) if has_zero_idx else s.spectrum_index
            desc = labels.get(s.spectrum_id, f"Spectrum #{disp_idx}")
            item: dict[str, Any] = {
                "points_df": df_pts,
                "label": f"{name}: {desc}" if len(ids) > 1 else desc,
                "step_str": step_str,
                "spectrum_index": disp_idx,
                "time_s": starts.get(s.spectrum_id, s.time_s),
                "spectrum_id": s.spectrum_id,
                "area_cm2": exp.get("area_cm2"),
                "area_confirmed": bool(exp.get("area_confirmed")),
            }
            if len(ids) > 1:
                item["color"] = OKABE_ITO_PALETTE[idx % len(OKABE_ITO_PALETTE)]
                item["show_legend"] = True
            items.append(item)
    return items, n_with


def drt_options_of(spec: PlotSpec) -> DRTOptions:
    """The DRT options stored in the spec (``analysis.drt``)."""
    d = ps.default_analysis(spec.kind).get("drt", {}) | dict(spec.analysis.get("drt", {}))
    return DRTOptions(
        lambda_mode=str(d["lambda_mode"]), lam=d.get("lam"), same_lambda=bool(d["same_lambda"]), method=str(d["method"])
    )


def render_drt_overlay(spec: PlotSpec, catalog: CatalogManager, ids: list[str], result: Any) -> None:
    """The DRT overlay of a spec from the **cache only**: opening a dashboard never starts a computation (a cold run takes tens of
    seconds). Spectra without a cached result give ``result.compute`` (what the panel's *Compute* button runs) and a message."""
    from kabal.ui.cycling_render import max_cycle_of, resolve_cycle_filter

    service = EISAnalysisService(catalog)
    _min_c, max_c = max_cycle_of(catalog, ids)
    cycle_filter = resolve_cycle_filter(spec.cycles.mode, spec.cycles.one, spec.cycles.pick, max_c)
    items, n_with = build_spectra_data(
        spec, catalog, ids, service, list(cycle_filter) if cycle_filter is not None else None
    )
    if n_with == 0:
        result.message = "These experiments have no EIS spectra."
        return
    if not items:
        result.message = "No spectra match this selection."
        return
    kk_opts = kk_options_of(spec)
    d_opts = drt_options_of(spec)
    sids = [it["spectrum_id"] for it in items]
    try:
        entries = service.drt(sids, kk_opts, d_opts, compute=False)
    except ValueError as exc:
        result.message = f"The DRT options of this panel are not valid: {exc}"
        return
    if len(entries) < len(sids):
        n_todo = len(sids) - len(entries)
        seconds = n_todo * catalog.get_drt_seconds_per_spectrum()
        result.compute = ComputeRequest(sids, kk_opts, d_opts, n_todo, seconds)
        result.message = f"Not computed · {n_todo} of {len(sids)} spectra to compute"
        return
    d = {**ps.default_display(spec.kind), **spec.display}
    drt_items: list[dict[str, Any]] = []
    for it in items:
        entry = entries[it["spectrum_id"]]
        r = entry.result
        own = entry.search if entry.search is not None else r
        drt_items.append(
            {
                "label": it["label"], "spectrum_id": it["spectrum_id"], "tau": r.tau, "gamma": r.gamma,
                "gamma_div10": r.gamma_div10, "gamma_x10": r.gamma_x10, "peaks": r.peaks(),
                "lambda_not_found": own.lambda_criterion != "manual" and not own.lambda_found,
                **({"color": it["color"]} if "color" in it else {}),
            }
        )  # fmt: skip
    flagged = [x["label"] for x in drt_items if x["lambda_not_found"]]
    if flagged:
        result.notes.append(f"{NOT_FOUND_NOTE} ({'; '.join(flagged)})" if len(drt_items) > 1 else NOT_FOUND_NOTE)
    first = entries[sids[0]].result
    if (
        len(sids) > 1
        and all(e.result.lambda_criterion == "manual" for e in entries.values())
        and d_opts.lambda_mode != "manual"
    ):
        result.notes.append(f"λ = {first.lam:.2g} (median of {len(sids)} optima, one for every spectrum)")
    elif len(sids) == 1:
        result.notes.append(f"λ = {first.lam:.2g}")
    result.figure = build_drt_figure(
        drt_items,
        show_sensitivity=bool(d["show_sensitivity"]) and len(drt_items) == 1,
        show_peaks=bool(d["show_peaks"]),
        show_grid=bool(d["show_grid"]),
        uirevision=f"{','.join(ids)}|drt|{','.join(sids)}|{d_opts.lambda_mode}",
    )


def compute_drt_for_panel(catalog: CatalogManager, request: Any) -> tuple[str, Any]:
    """Run the computation a panel waits for (inside a cancellable busy task) and fold its duration into the project's running
    seconds per spectrum. Returns ``("ok", entries)``, ``("cancelled", exc)`` or ``("error", message)`` (see ``compute_drt_task``)."""
    import time

    from kabal.ui.drt_progress import compute_drt_task

    service = EISAnalysisService(catalog)
    t0 = time.perf_counter()
    outcome = compute_drt_task(
        service, list(request.spectrum_ids), request.kk, request.drt, log_name="Dashboard DRT computation"
    )
    if outcome[0] == "ok":
        try:
            catalog.record_drt_time(time.perf_counter() - t0, int(request.n_to_compute))
        except Exception:
            logger.exception("Could not record the DRT computation time")
    return outcome


def render_eis_spec(
    spec: PlotSpec, catalog: CatalogManager, ids: list[str], result: Any, *, is_dashboard: bool = True
) -> None:
    """Fill ``result`` (a ``panel_render.RenderResult``) with the figure of a Nyquist / Bode / KK spec, or a message."""
    from kabal.ui.cycling_render import max_cycle_of, resolve_cycle_filter

    service = EISAnalysisService(catalog)
    _min_c, max_c = max_cycle_of(catalog, ids)
    cycle_filter = resolve_cycle_filter(spec.cycles.mode, spec.cycles.one, spec.cycles.pick, max_c)
    items, n_with = build_spectra_data(
        spec, catalog, ids, service, list(cycle_filter) if cycle_filter is not None else None
    )
    if n_with == 0:
        result.message = "These experiments have no EIS spectra."
        return
    if not items:
        result.message = "No spectra match this selection."
        return
    kk_opts = kk_options_of(spec)
    kk_items: list[dict[str, Any]] = []
    for item in items:
        sid = item["spectrum_id"]
        try:
            df_pts, flags, kk = service.points_for_plot(sid, kk_opts)
        except Exception as exc:  # shown, never silent: that spectrum is plotted without KK flags
            logger.exception("Lin-KK failed for spectrum %s", sid)
            result.notes.append(f"Lin-KK failed for {item['label']}: {exc}")
            continue
        item["points_df"] = df_pts
        if flags is not None:
            item["flag_mask"] = flags
        kk_items.append(
            {"label": item["label"], "freq": service.arrays(sid)[0], "res_re": kk.res_re_pct, "res_im": kk.res_im_pct}
            | ({"excluded": flags} if kk_opts.exclude_flagged else {})
        )
    d = {**ps.default_display(spec.kind), **spec.display}
    uirev = f"{','.join(ids)}|{spec.kind}|{spec.spectra}|{kk_opts}"
    first = items[0]
    area, area_conf = (first.get("area_cm2"), first.get("area_confirmed", False)) if len(ids) == 1 else (None, False)
    fig: go.Figure
    if spec.kind == "nyquist":
        marker = d.get("frequency_markers", {})
        fig = build_nyquist_figure(
            spectra_data=items,
            area_cm2=area,
            area_confirmed=area_conf,
            normalize_area=bool(d["normalize_area"]),
            frequency_marker_mode=_marker_view("marker_mode", marker.get("mode", "none")),
            custom_frequency_markers=str(marker.get("custom", "")),
            frequency_label_on=_marker_view("marker_label_on", marker.get("label_on", "first_spectrum_only")),
            max_z_re=d.get("max_z_re"),
            equal_axes=bool(d["equal_axes"]),
            exclude_negative_z_re=bool(d["exclude_negative_z_re"]),
            show_grid=bool(d["show_grid"]),
            uirevision=uirev,
            is_dashboard=is_dashboard,
        )  # fmt: skip
    elif spec.kind == "bode":
        fig = build_bode_figure(
            spectra_data=items, area_cm2=area, area_confirmed=area_conf, normalize_area=bool(d["normalize_area"]),
            show_grid=bool(d["show_grid"]), uirevision=uirev, is_dashboard=is_dashboard,
        )  # fmt: skip
    else:
        if not kk_items:
            result.message = "Lin-KK could not be computed for these spectra."
            return
        fig = build_kk_figure(
            items=kk_items, threshold_pct=kk_opts.threshold_pct, show_grid=bool(d["show_grid"]), uirevision=uirev
        )
    n_flagged = sum(int(it["flag_mask"].sum()) for it in items if it.get("flag_mask") is not None)
    if n_flagged and spec.kind in ("nyquist", "bode"):
        what = "are excluded from the DRT" if kk_opts.exclude_flagged else "fail the Lin-KK threshold of"
        thr = f" (|KK residual| > {kk_opts.threshold_pct:g} %)" if kk_opts.exclude_flagged else f" {kk_opts.threshold_pct:g} %"
        result.notes.append(f"{n_flagged} point(s) {what}{thr} (hollow).")
    result.figure = fig
