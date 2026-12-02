"""DRT controller of the EIS workspace (Phase 9b.1 item 4, Phase 9c).

One-click "Compute DRT" with defaults (TR-RBF, GCV, same lambda for all shown spectra, series C0
Auto, Lin-KK exclusion as set in the shared KK controls). Results are cached in the project, so the
workspace shows cached results immediately when the selection or options match a previous computation.
tau = 1/(2 pi f_c) everywhere (design doc 1.1).
"""

from __future__ import annotations

import html
import io
import logging
import re
from collections.abc import Callable
from typing import Any

import panel as pn

from kabal.core.analysis.drt import CRITERION_TOOLTIP, criterion_constants_note
from kabal.core.analysis.drt_tracking import BOTH, EvoGroup, Track, TrackName
from kabal.core.analysis.eis import format_measured_freq
from kabal.storage.eis_analysis import DRTEntry, DRTOptions
from kabal.storage.eis_export import build_export, export_filename, safe_name
from kabal.ui.app_style import StyledPlotly
from kabal.ui.axis_range_controls import AxisRangeControls
from kabal.ui.busy import _safe_execute, run_busy
from kabal.ui.drt_evolution import KIND_OF_VIEW, EvolutionControls, build_series, group_meta
from kabal.ui.drt_progress import cancelled_message, compute_drt_task
from kabal.ui.eis_analysis_plots import (
    CRITERION_LABELS,
    NOT_FOUND_NOTE,
    SENSITIVITY_TOOLTIP,
    build_criterion_figure,
    build_drt_figure,
    lambda_in_use_text,
    lambda_readout,
    peak_hover,
)
from kabal.ui.kk_panel import c0_evidence_text
from kabal.ui.section_card import section_card

logger = logging.getLogger(__name__)

LAMBDA_MODE_LABELS = {
    "GCV + tol": "gcvtol",
    "GCV": "gcv",
    "mGCV": "mgcv",
    "rGCV": "rgcv",
    "L-curve": "lcurve",
    "Manual": "manual",
}
SAME_LAMBDA_TIP = (
    "Use one regularisation parameter (the median of the per-spectrum optima) for every shown spectrum. "
    "Different lambdas smooth spectra differently, which creates apparent peak shifts between cycles. "
    "The KK exclusion (threshold and 'Remove' mode) is likewise one setting for every spectrum."
)
#: 2026-12-02: a change of the Lin-KK input (threshold, exclusion, its mode) marks a computed DRT outdated; it is never recomputed
#: behind the user's back.
OUTDATED_MSG = "DRT outdated: the Lin-KK input changed. Click Compute DRT to recompute."
_EXCLUDE_MODE_TEXT = {"ends": "only from the ends", "any": "any point"}
EMPTY_HINT = (
    "<div style='display:flex; align-items:center; justify-content:center; height:100%; color:#5b5e64; "
    "text-align:center; font-size:14px; padding:20px;'>{msg}</div>"
)


def drt_params_html(entry: DRTEntry, label: str) -> str:
    """All parameters of one DRT result (shown in the expanded view)."""
    r = entry.result
    kk_txt = (
        f"excluded {entry.excluded_count} of {entry.n_total} points (|KK residual| > {entry.kk_threshold_pct:g} %, "
        f"{_EXCLUDE_MODE_TEXT.get(entry.kk_exclude_mode or 'any', 'any point')})"
        if entry.kk_threshold_pct is not None
        else "no points excluded"
    )
    c0_value = f"; C0 = {r.c0:.3g} F" if r.c0 is not None else ""
    c0_txt = c0_evidence_text({**r.c0_info, "resolved": r.c0_used}) + c0_value
    rows = [
        ("Spectrum", label),
        ("Method", "TR-RBF (Gaussian RBF, Tikhonov, derivative order 2, non-negative)"),
        ("λ in use", lambda_in_use_text(r, entry.search)),
        (
            "λ criterion",
            CRITERION_LABELS.get(r.lambda_criterion, r.lambda_criterion)
            + (f" — {note}" if (note := criterion_constants_note(r.lambda_criterion)) else ""),
        ),
        *(
            [("⚠ Warning", NOT_FOUND_NOTE)]
            if (own := entry.search if entry.search is not None else r).lambda_criterion != "manual"
            and not own.lambda_found
            else []
        ),
        ("R∞", f"{r.r_inf:.4g} Ω"),
        ("L0", f"{r.l0:.3g} H"),
        ("Series C0", c0_txt),
        ("Points", f"{r.n_points} used; {kk_txt}"),
        ("Frequency range", f"{format_measured_freq(r.f_min_hz)} – {format_measured_freq(r.f_max_hz)}"),
        ("RBF ε", f"{r.epsilon:.4g}"),
        ("τ convention", "τ = 1/(2π f_c)"),
        ("Engine", f"{r.engine} {r.engine_version}"),
    ]
    body = "".join(
        f"<tr><td style='padding:2px 10px 2px 0; color:#5b5e64; vertical-align:top;'>{html.escape(k)}</td>"
        f"<td style='padding:2px 0;'>{html.escape(v)}</td></tr>"
        for k, v in rows
    )
    peaks = r.peaks()
    if peaks:
        pk = "".join(
            f"<tr><td>{p.label}</td><td>{p.tau_s:.3g}</td><td>{format_measured_freq(p.f_c_Hz)}</td>"
            f"<td>{p.r_peak_Ohm:.3g}</td><td>{'yes' if p.robust else 'no' if p.robust is not None else ''}</td>"
            f"<td>{'near limit' if p.near_limit else ''}</td></tr>"
            for p in peaks
        )
        peak_tbl = (
            "<div style='font-weight:600; margin:8px 0 2px 0;'>Peaks</div>"
            "<table style='font-size:12px; border-collapse:collapse;'><tr><th>Peak</th><th>τ (s)</th>"
            f"<th>f<sub>c</sub></th><th>R (Ω)</th><th>Robust</th><th></th></tr>{pk}</table>"
        )
    else:
        peak_tbl = "<div style='margin-top:8px; color:#5b5e64;'>No peaks above the prominence threshold.</div>"
    return f"<table style='font-size:12px; border-collapse:collapse;'>{body}</table>{peak_tbl}"


class ExportButtons:
    """ "Export DRT CSV" and "Export spectrum CSV (DRTtools)" download buttons.

    ``get_context`` returns ``None`` (nothing computed) or a dict with ``catalog``, ``service``,
    ``selection`` (spectrum_id / label / dataset_id), ``entries``, ``kk_opts`` and ``stem``.
    """

    def __init__(self, get_context: Callable[[], dict[str, Any] | None]) -> None:
        self._get_context = get_context
        self.drt_btn = pn.widgets.FileDownload(
            label="Export DRT CSV", filename="drt.csv", callback=lambda: self._payload("drt"),
            button_type="default", sizing_mode="stretch_width", disabled=True, margin=0,
        )  # fmt: skip
        self.spec_btn = pn.widgets.FileDownload(
            label="Export spectrum CSV (DRTtools)", filename="spectrum.csv", callback=lambda: self._payload("spectrum"),
            button_type="default", sizing_mode="stretch_width", disabled=True, margin=0,
        )  # fmt: skip
        self.row = pn.Column(
            self.drt_btn,
            self.spec_btn,
            sizing_mode="stretch_width",
            styles={"gap": "8px", "min-width": "0"},
            margin=(8, 0, 0, 0),
        )

    def update(self) -> None:
        """Enable the buttons and set the download names from the current results."""
        ctx = self._get_context()
        ok = bool(ctx and ctx["entries"])

        def _ui() -> None:
            self.drt_btn.disabled = self.spec_btn.disabled = not ok
            if ok and ctx:
                for kind, btn in (("drt", self.drt_btn), ("spectrum", self.spec_btn)):
                    btn.filename = export_filename(kind, ctx["selection"], ctx["entries"], ctx["stem"])

        _safe_execute(_ui)

    def _payload(self, kind: str) -> io.BytesIO:
        ctx = self._get_context()
        if not ctx or not ctx["entries"]:
            raise ValueError("Nothing to export: compute the DRT first.")
        _name, data = build_export(
            kind, ctx["catalog"], ctx["service"], ctx["selection"], ctx["entries"], ctx["kk_opts"], ctx["stem"]
        )
        return io.BytesIO(data)


class DRTCard:
    """DRT controller of the EIS workspace: options, compute / cache, plot, criterion curve and details.

    The spectra shown follow the view's EIS selection (All / One / Pick, one source of truth); the Lin-KK
    threshold and exclusion are the view's ``KKOptionsPanel``. The DRT tab of the workspace places
    ``controls`` in its side panel and ``pane`` / ``hint`` in its plot area.
    """

    def __init__(self, view: Any) -> None:
        self.view = view
        self.entries: dict[str, DRTEntry] = {}
        self.shown_ids: list[str] = []
        self.items: list[dict[str, Any]] = []
        self.not_found_labels: list[str] = []  # shown spectra whose λ criterion found no interior optimum
        self._token = 0
        self._computing = False
        self._has_computed = False
        self._kk_outdated = False  # the Lin-KK input changed since the last computation (no cached result for it)
        self.active = False  # True while the DRT tab is shown (the plot and hint are only visible then)

        self.compute_btn = pn.widgets.Button(name="Compute DRT", button_type="primary", width=120, margin=(0, 0, 0, 0))
        self.status = pn.pane.HTML("", margin=(6, 0, 0, 0), styles={"font-size": "12px", "color": "#5b5e64"})
        self.method_sel = pn.widgets.Select(
            name="Method", options=["TR-RBF"], value="TR-RBF", disabled=True, sizing_mode="stretch_width", margin=0
        )

        self.lambda_sel = pn.widgets.Select(
            name="λ selection",
            options=list(LAMBDA_MODE_LABELS),
            value="GCV + tol",
            sizing_mode="stretch_width",
            margin=0,
        )
        self.lambda_input = pn.widgets.TextInput(
            name="λ (e.g. 3e-5)", placeholder="3e-5", sizing_mode="stretch_width", visible=False, margin=0
        )
        self.criterion_tip = pn.widgets.TooltipIcon(value=CRITERION_TOOLTIP, visible=False, margin=(18, 0, 0, 0))
        self.same_lambda_chk = pn.widgets.Checkbox(
            name="Same λ for all spectra",
            value=True,
            visible=False,
            margin=(4, 0, 0, 0),
            css_classes=["kabal-same-lambda"],
        )
        self.same_lambda_tip = pn.widgets.TooltipIcon(value=SAME_LAMBDA_TIP, visible=False, margin=(4, 0, 0, 0))
        self.sens_chk = pn.widgets.Checkbox(
            name="Sensitivity (λ/10, ×10)", value=True, margin=(4, 0, 0, 0), css_classes=["kabal-sensitivity"]
        )
        self.sens_tip = pn.widgets.TooltipIcon(value=SENSITIVITY_TOOLTIP, margin=(4, 0, 0, 0))
        self.peaks_chk = pn.widgets.Checkbox(name="Peaks", value=True, margin=(4, 0, 0, 0))
        self.readout = pn.pane.HTML("", margin=(6, 0, 0, 0), styles={"font-size": "12px", "color": "#1c1d1f"})

        self.kk_used = pn.pane.HTML("", margin=(6, 0, 0, 0), styles={"font-size": "12px", "color": "#1c1d1f"})
        self.kk_link = pn.widgets.Button(
            name="view residuals (KK tab)", button_type="light", sizing_mode="stretch_width", margin=0
        )

        # Phase 8d review round: listed in the Style panel (curve colours) and given axis ranges, under the kind of the view shown
        self.pane = StyledPlotly(
            style_group="experiment", kind_fn=self._style_kind, style_label="DRT",
            sizing_mode="stretch_both", visible=False, margin=0,
            styles={"width": "100%", "height": "100%", "margin": "0 auto"},
            config={"responsive": True, "scrollZoom": False, "displayModeBar": "hover"},
        )  # fmt: skip
        self.hint = pn.pane.HTML(
            EMPTY_HINT.format(msg="Click <b>&nbsp;Compute DRT&nbsp;</b> to analyse the shown spectra."),
            visible=True,
            sizing_mode="stretch_both",
        )

        # side-panel details: criterion curve of one spectrum and all its parameters
        self.exp_spectrum_sel = pn.widgets.Select(name="Details of", options=[], sizing_mode="stretch_width", margin=0)
        self.exp_criterion_pane = StyledPlotly(
            height=260, sizing_mode="stretch_width", style_group="experiment", style_kind="drt_criterion", style_label="DRT criterion",
            config={"responsive": True, "scrollZoom": False, "displayModeBar": False},
        )  # fmt: skip
        self.exp_params = pn.pane.HTML("", sizing_mode="stretch_width")

        self.exports = ExportButtons(self._export_context)
        self.evo = EvolutionControls(self._on_evo_change)
        self.evo.set_rename_handler(self._rename_track)
        self.evo.set_reset_handler(self._reset_track_names)
        self.controls = self._build_controls()
        self._wire()

    def _export_context(self) -> dict[str, Any] | None:
        """Data for the export buttons (None when nothing is computed for the shown spectra)."""
        view = self.view
        svc = view._ensure_eis_service()
        if svc is None or view.catalog is None or not self.entries:
            return None
        by_id = {s.spectrum_id: s for s in view.eis_spectra}
        selection = [
            {"spectrum_id": sid, "label": self.label_of(by_id[sid]), "dataset_id": by_id[sid].dataset_id}
            for sid in self.shown_ids
            if sid in by_id and sid in self.entries
        ]
        return {
            "catalog": view.catalog,
            "service": svc,
            "selection": selection,
            "entries": {s["spectrum_id"]: self.entries[s["spectrum_id"]] for s in selection},
            "kk_opts": view._kk_panel.opts,
            "stem": f"kabal_{safe_name(str(view.active_experiment_id))}",
        }

    # ------------------------------------------------------------------ layout

    def _build_controls(self) -> pn.Column:
        """The DRT section of the workspace side panel: three collapsible cards (DRT open, Lin-KK input and DRT details collapsed) and the exports."""
        main = section_card(
            "DRT",
            pn.Row(self.compute_btn, self.status, styles={"align-items": "center", "gap": "8px", "flex-wrap": "wrap", "min-width": "0"}, margin=0),
            self.evo.controls,
            self.method_sel,
            pn.Row(self.lambda_sel, self.criterion_tip, sizing_mode="stretch_width", styles={"align-items": "flex-end", "gap": "4px", "min-width": "0"}, margin=0),
            self.lambda_input,
            pn.Row(self.same_lambda_chk, self.same_lambda_tip, styles={"align-items": "center", "gap": "4px", "min-width": "0"}, margin=0),
            pn.Row(self.sens_chk, self.sens_tip, styles={"align-items": "center", "gap": "4px", "min-width": "0"}, margin=0),
            self.peaks_chk,
            self.readout,
            css="kabal-drt-main", open=True,
        )  # fmt: skip
        self.ranges = AxisRangeControls(lambda: self.pane)
        plot_options = section_card("Plot options", self.ranges.box, css="kabal-drt-plot-options", summary=self.ranges.summary)
        kk_input = section_card(
            "Lin-KK input",
            self.kk_used,
            self.kk_link,
            css="kabal-drt-kk-input",
            summary=lambda: re.sub(r"<[^>]+>", " ", str(self.kk_used.object)).strip(),
        )
        details = section_card(
            "DRT details", self.exp_spectrum_sel, self.exp_criterion_pane, self.exp_params, css="kabal-drt-details"
        )
        return pn.Column(
            main, plot_options, kk_input, details,
            self.exports.row,
            sizing_mode="stretch_width",
            css_classes=["kabal-drt-controls"],
            styles={"gap": "10px", "min-width": "0", "flex-shrink": "0", "max-height": "none"},
            margin=0,
        )  # fmt: skip

    def _wire(self) -> None:
        self.compute_btn.on_click(lambda _e: self.compute())
        self.lambda_sel.param.watch(self._on_lambda_mode, "value")
        for w in (self.lambda_input, self.same_lambda_chk):
            w.param.watch(lambda _e: self.refresh(), "value")
        for w in (self.sens_chk, self.peaks_chk):
            w.param.watch(lambda _e: self._redraw(), "value")
        self.exp_spectrum_sel.param.watch(lambda _e: self._fill_exp_details(), "value")
        self.kk_link.on_click(lambda _e: self.view._eis_ws.select_tab("KK"))

    # ------------------------------------------------------------------ selection (the view's EIS selection)

    def shown_specs(self) -> list[Any]:
        """Spectra shown: the view's All / One / Pick selection (the same as the Nyquist plot)."""
        return self.view._chosen_eis_specs()

    def label_of(self, spec: Any) -> str:
        """Physical label of a spectrum (shared with the EIS plots)."""
        lbl = self.view._eis_derived_labels.get(spec.spectrum_id)
        return lbl or f"Spectrum #{spec.spectrum_index}"

    def sync_visibility(self) -> None:
        """Plot or hint visible according to the tab and to whether results exist."""
        has = bool(self.entries)
        self.pane.visible = self.active and has
        self.hint.visible = self.active and not has

    def status_text(self) -> str:
        """``computed (cached)`` when every shown spectrum has a result, else ``not computed``."""
        if self._computing:
            return "computing…"
        shown = [s.spectrum_id for s in self.shown_specs()]
        if shown and self.entries and all(sid in self.entries for sid in shown):
            return "computed (cached)"
        return "outdated" if self._kk_outdated else "not computed"

    def on_kk_changed(self) -> None:
        """A Lin-KK option changed: a computed DRT is marked outdated unless the cache holds the new input (``refresh``)."""
        if self._has_computed and self.view.eis_spectra:
            self._kk_outdated = True

    def kk_summary_text(self) -> str:
        """``N of M points used`` for the shown spectra (with the KK threshold)."""
        svc = self.view._ensure_eis_service()
        opts = self.view._kk_panel.opts
        if svc is None or not self.shown_ids:
            return ""
        total = used = flagged = 0
        try:
            for sid in self.shown_ids:
                kk = svc.kk(sid, opts)
                n_pass = int(kk.pass_mask(opts.threshold_pct).sum())
                total += kk.n_points
                flagged += kk.n_points - n_pass
                used += kk.n_points - int(svc.excluded(sid, opts).sum())
        except Exception as exc:
            logger.exception("Lin-KK failed while counting points")
            return f"Lin-KK unavailable: {html.escape(str(exc))}"
        text = f"<b>{used} of {total} points used</b>"
        if not opts.exclude_flagged and flagged:
            text += f" ({flagged} KK-flagged, not excluded)"
        elif opts.exclude_flagged and flagged > total - used:
            text += f" ({flagged - (total - used)} interior KK-flagged point(s) kept)"
        return text + f" · threshold {opts.threshold_pct:g} %"

    def _apply_view_state(self) -> None:
        """Heatmap and Peak tracking need the same λ for every spectrum: force the checkbox ON and lock it."""
        need = self.evo.needs_same_lambda
        if need and not self.same_lambda_chk.value:
            self.same_lambda_chk.value = True
        self.same_lambda_chk.disabled = need
        self.same_lambda_tip.disabled = need

    def _style_kind(self) -> str:
        """The PlotSpec kind of the DRT view shown (the key of its curve colours and axis ranges)."""
        evo = getattr(self, "evo", None)
        return KIND_OF_VIEW.get(evo.view_sel.value, "drt_overlay") if evo is not None else "drt_overlay"

    def _on_evo_change(self) -> None:
        """The view or one of its options changed."""
        _safe_execute(self._apply_view_state)
        self._redraw()

    def _names_for(self, experiment_id: str) -> list[TrackName]:
        catalog = self.view.catalog
        return catalog.get_drt_track_names(experiment_id) if catalog is not None else []

    def _rename_track(
        self, experiment_id: str, direction: str, track: Track, band: TrackName | None, new_name: str, only_dir: bool
    ) -> None:
        """Store (or clear) the user's name of a track; names are kept per experiment."""
        catalog = self.view.catalog
        if catalog is None:
            return
        try:
            catalog.set_drt_track_name(
                experiment_id, track.median_log10_tau, new_name, direction if only_dir else BOTH, replaces=band
            )
        except Exception:
            logger.exception("Could not store the track name")
            self._set(self.status, "object", "<span style='color:#b91c1c;'>Could not store the track name.</span>")
            return
        self._redraw()

    def _reset_track_names(self) -> None:
        catalog = self.view.catalog
        if catalog is not None and self.view.active_experiment_id:
            catalog.clear_drt_track_names(str(self.view.active_experiment_id))
            self._redraw()

    def evo_groups(self) -> list[EvoGroup]:
        """The shown spectra as one group (this experiment) for the evolution views."""
        view = self.view
        entries = {sid: self.entries[sid] for sid in self.shown_ids if sid in self.entries}
        labels = {s.spectrum_id: self.label_of(s) for s in view.eis_spectra}
        specs = [s for s in view.eis_spectra if s.spectrum_id in entries]
        meta = group_meta(entries, view._kk_panel.opts)
        eid = str(view.active_experiment_id)
        return [EvoGroup(eid, eid, build_series(specs, labels, entries), None, meta)]

    def _on_lambda_mode(self, event: Any) -> None:
        self.lambda_input.visible = event.new == "Manual"
        self.criterion_tip.visible = event.new in ("mGCV", "rGCV")
        self.refresh()

    # ------------------------------------------------------------------ options

    def options(self) -> DRTOptions:
        """Current DRT options; raises ValueError for an invalid manual lambda."""
        mode = LAMBDA_MODE_LABELS[self.lambda_sel.value]
        lam = None
        if mode == "manual":
            raw = self.lambda_input.value.strip()
            try:
                lam = float(raw)
            except ValueError as exc:
                raise ValueError("enter a positive λ, e.g. 1e-4") from exc
            if not lam > 0:
                raise ValueError("λ must be positive")
        return DRTOptions(lambda_mode=mode, lam=lam, same_lambda=bool(self.same_lambda_chk.value))

    # ------------------------------------------------------------------ refresh / compute

    def _set(self, widget: Any, attr: str, value: Any) -> None:
        _safe_execute(lambda: setattr(widget, attr, value))

    def refresh(self) -> None:
        """Re-evaluate visibility, selection and the cached state (never computes)."""
        view = self.view
        specs = self.shown_specs()
        has = bool(view.eis_spectra)
        self.shown_ids = [s.spectrum_id for s in specs]

        def _ui() -> None:
            self.same_lambda_chk.visible = len(specs) > 1 and self.lambda_sel.value != "Manual"
            self.same_lambda_tip.visible = self.same_lambda_chk.visible
            self.sens_chk.disabled = (
                len(specs) != 1 or not self.evo.is_overlay
            )  # sensitivity: Overlay of ONE spectrum only
            self._apply_view_state()
            self.kk_used.object = self.kk_summary_text()

        _safe_execute(_ui)
        if not has or self._computing:
            return
        svc = view._ensure_eis_service()
        if svc is None:
            return
        try:
            entries = svc.drt(self.shown_ids, view._kk_panel.opts, self.options(), compute=False)
        except ValueError as exc:
            self._show_empty(f"Invalid DRT option: {exc}")
            return
        except Exception as exc:
            logger.exception("Reading the DRT cache failed")
            self._show_empty(f"Could not read cached DRT: {exc}")
            return
        if len(entries) == len(self.shown_ids) and entries:
            self.entries = entries
            self._kk_outdated = False
            self._redraw()
            self._set(self.status, "object", f"{len(entries)} of {len(self.shown_ids)} computed (cached)")
        elif self._kk_outdated:
            self.entries = {}
            self._show_empty(OUTDATED_MSG)
            self._set(self.status, "object", f"<span style='color:#b45309;'>{OUTDATED_MSG}</span>")
        else:
            self.entries = {}
            self._show_empty(None)
            self._set(self.status, "object", f"Not computed — {len(self.shown_ids)} spectra shown")
            if self._has_computed and view._eis_ws.is_open_on("DRT"):
                self.compute()  # workspace on the DRT tab: changing the selection computes (cache first)
        view._update_eis_status()

    def _show_empty(self, msg: str | None) -> None:
        def _ui() -> None:
            self.pane.visible = False
            self.hint.visible = self.active
            self.hint.object = EMPTY_HINT.format(
                msg=html.escape(msg) if msg else "Click <b>&nbsp;Compute DRT&nbsp;</b> to analyse the shown spectra."
            )
            self.readout.object = ""

        _safe_execute(_ui)
        self.exports.update()
        self.view._update_eis_status()

    def compute(self) -> None:
        """Compute (or fetch from cache) the DRT of the shown spectra in the background."""
        view = self.view
        specs = self.shown_specs()
        if not specs:
            return
        svc = view._ensure_eis_service()
        if svc is None:
            return
        try:
            d_opts = self.options()
        except ValueError as exc:
            self._set(self.status, "object", f"<span style='color:#b91c1c;'>Invalid λ: {html.escape(str(exc))}</span>")
            return
        kk_opts = view._kk_panel.opts
        ids = [s.spectrum_id for s in specs]
        self._token += 1
        token = self._token
        self._computing = True
        self._set(self.status, "object", f"Computing {len(ids)} spectra…")

        def _task() -> tuple[str, Any]:
            return compute_drt_task(svc, ids, kk_opts, d_opts, log_name="DRT computation")

        def _done(result: tuple[str, Any]) -> None:
            if token != self._token:
                return
            self._computing = False
            kind, payload = result
            if kind == "cancelled":
                self.status.object = cancelled_message(payload)
                return
            if kind == "error":
                self.entries = {}
                self._show_empty(f"DRT failed: {payload}")
                self.status.object = f"<span style='color:#b91c1c;'>DRT failed: {html.escape(str(payload))}</span>"
                return
            self.shown_ids = ids
            self.entries = {sid: e for sid, e in payload.items() if sid in ids}
            self._has_computed = True
            self._kk_outdated = False
            self._redraw()
            self.status.object = f"{len(payload)} of {len(ids)} computed"
            self.view._update_eis_status()

        run_busy(_task, on_done=_done, label="Computing DRT…", cancellable=True)

    # ------------------------------------------------------------------ drawing

    def _redraw(self) -> None:
        if not self.entries:
            return
        # only the spectra currently shown contribute to the curves, the axis ranges and the legend
        self.entries = {sid: e for sid, e in self.entries.items() if sid in self.shown_ids}
        items: list[dict[str, Any]] = []
        eis_items = {s.spectrum_id: s for s in self.view.eis_spectra}
        for sid in self.shown_ids:
            entry = self.entries.get(sid)
            if entry is None:
                continue
            r = entry.result
            own = entry.search if entry.search is not None else r
            items.append(
                {
                    "label": self.label_of(eis_items[sid]) if sid in eis_items else sid,
                    "spectrum_id": sid,
                    "lambda_not_found": own.lambda_criterion != "manual" and not own.lambda_found,
                    "tau": r.tau,
                    "gamma": r.gamma,
                    "gamma_div10": r.gamma_div10,
                    "gamma_x10": r.gamma_x10,
                    "peaks": r.peaks(),
                }
            )
        self.items = items
        n = len(items)
        uirev = f"{self.view.active_experiment_id}|drt|{','.join(self.shown_ids)}|{self.lambda_sel.value}|{n}"
        if self.evo.is_overlay:
            fig = build_drt_figure(
                items,
                show_sensitivity=bool(self.sens_chk.value),
                show_peaks=bool(self.peaks_chk.value),
                show_grid=self.view.show_grid,
                uirevision=uirev,
            )
            self.evo.last_gts = []
            _safe_execute(lambda: setattr(self.evo.note, "object", ""))
        else:
            fig = self.evo.figure(
                self.evo_groups(), self._names_for,
                show_peaks=bool(self.peaks_chk.value), show_grid=self.view.show_grid,
                uirevision=f"{uirev}|{self.evo.view}|{self.evo.x_sel.value}|{self.evo.track_x_sel.value}|{self.evo.y_sel.value}",
            )  # fmt: skip
        self.evo.update_exports(f"kabal_{safe_name(str(self.view.active_experiment_id))}")
        first = self.entries[self.shown_ids[0]].result if self.shown_ids and self.shown_ids[0] in self.entries else None
        if first is not None:
            if (
                n > 1
                and all(e.result.lambda_criterion == "manual" for e in self.entries.values())
                and self.lambda_sel.value != "Manual"
            ):
                text = f"λ = {first.lam:.2g} (median of {n} optima, {self.lambda_sel.value})"
            else:
                text = lambda_readout(first)
            if first.c0_used or first.c0 is not None:
                text += " · C0 on"
            readout = html.escape(text)
        else:
            readout = ""
        flagged = [it["label"] for it in items if it["lambda_not_found"]]
        if flagged:
            which = f" ({html.escape('; '.join(flagged))})" if n > 1 else ""
            readout += f"<div style='color:#b45309; font-weight:600;'>⚠ {html.escape(NOT_FOUND_NOTE)}{which}</div>"
        self.not_found_labels = flagged

        def _ui() -> None:
            self.pane.object = fig
            self.pane.visible = self.active
            self.hint.visible = False
            self.readout.object = readout
            self.kk_used.object = self.kk_summary_text()
            self.fill_details()

        _safe_execute(_ui)
        self.exports.update()
        self.view._update_eis_status()

    # ------------------------------------------------------------------ details (side panel)

    def fill_details(self) -> None:
        """Fill the side-panel details: criterion curve with the λ in use and every parameter."""
        labels = {it["spectrum_id"]: it["label"] for it in self.items}
        self.exp_spectrum_sel.options = {lbl: sid for sid, lbl in labels.items()}
        if labels and self.exp_spectrum_sel.value not in labels:
            self.exp_spectrum_sel.value = next(iter(labels))
        self._fill_exp_details()

    def _fill_exp_details(self) -> None:
        sid = self.exp_spectrum_sel.value
        entry = self.entries.get(sid) if sid else None
        if entry is None:
            self.exp_criterion_pane.object = None
            self.exp_params.object = ""
            return
        label = next((it["label"] for it in self.items if it["spectrum_id"] == sid), sid)
        search = entry.search
        if search is not None and len(search.criterion_values):
            self.exp_criterion_pane.object = build_criterion_figure(
                search,
                entry.result.lam,
                label,
                show_grid=self.view.show_grid,
                uirevision=f"crit|{sid}",
                result=entry.result,
            )
        else:
            self.exp_criterion_pane.object = None
        self.exp_params.object = drt_params_html(entry, label)

    def peak_rows(self) -> list[dict[str, Any]]:
        """Flat peak list of the shown results (for tests and exports)."""
        rows = []
        for it in self.items:
            for p in it["peaks"]:
                rows.append({"label": it["label"], "peak": p.label, "tau_s": p.tau_s, "f_c_Hz": p.f_c_Hz,
                             "R_Ohm": p.r_peak_Ohm, "near_limit": p.near_limit,
                             "hover": peak_hover(p, bool(it.get("lambda_not_found")))})  # fmt: skip
        return rows
