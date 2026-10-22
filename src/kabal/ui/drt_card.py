"""DRT card of the Experiment view (Phase 9b.1 item 4).

One-click "Compute DRT" with defaults (TR-RBF, GCV, same lambda for all shown spectra, series C0
Auto, Lin-KK exclusion as set in the EIS card options). Results are cached in the project, so the
card shows cached results immediately when the selection or options match a previous computation.
tau = 1/(2 pi f_c) everywhere (design doc 1.1).
"""

from __future__ import annotations

import html
import io
import logging
from collections.abc import Callable
from typing import Any

import panel as pn

from kabal.core.analysis.drt import CRITERION_TOOLTIP, criterion_constants_note
from kabal.core.analysis.eis import format_measured_freq
from kabal.core.analysis.profiles import parse_cycle_spec
from kabal.storage.eis_analysis import DRTEntry, DRTOptions
from kabal.storage.eis_export import build_export, export_filename, safe_name
from kabal.ui.busy import _safe_execute, run_busy
from kabal.ui.eis_analysis_plots import (
    CRITERION_LABELS,
    NOT_FOUND_NOTE,
    SENSITIVITY_TOOLTIP,
    build_criterion_figure,
    build_drt_figure,
    build_kk_figure,
    lambda_in_use_text,
    lambda_readout,
    peak_hover,
)
from kabal.ui.kk_panel import THRESHOLD_LABELS, c0_evidence_text
from kabal.ui.properties_sidebar import TOGGLE_BUTTON_GROUP_CSS

logger = logging.getLogger(__name__)

LAMBDA_MODE_LABELS = {"GCV + tol": "gcvtol", "GCV": "gcv", "mGCV": "mgcv", "rGCV": "rgcv", "L-curve": "lcurve", "Manual": "manual"}
SAME_LAMBDA_TIP = (
    "Use one regularisation parameter (the median of the per-spectrum optima) for every shown spectrum. "
    "Different lambdas smooth spectra differently, which creates apparent peak shifts between cycles."
)
EMPTY_HINT = (
    "<div style='display:flex; align-items:center; justify-content:center; height:100%; color:#5b5e64; "
    "text-align:center; font-size:14px; padding:20px;'>{msg}</div>"
)


def drt_params_html(entry: DRTEntry, label: str) -> str:
    """All parameters of one DRT result (shown in the expanded view)."""
    r = entry.result
    kk_txt = (
        f"excluded {entry.excluded_count} of {entry.n_total} points (Lin-KK threshold "
        f"{entry.kk_threshold_pct:g} %)"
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
            if (own := entry.search if entry.search is not None else r).lambda_criterion != "manual" and not own.lambda_found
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
    """"Export DRT CSV" and "Export spectrum CSV (DRTtools)" download buttons.

    ``get_context`` returns ``None`` (nothing computed) or a dict with ``catalog``, ``service``,
    ``selection`` (spectrum_id / label / dataset_id), ``entries``, ``kk_opts`` and ``stem``.
    """

    def __init__(self, get_context: Callable[[], dict[str, Any] | None]) -> None:
        self._get_context = get_context
        self.drt_btn = pn.widgets.FileDownload(
            label="Export DRT CSV", filename="drt.csv", callback=lambda: self._payload("drt"),
            button_type="default", width=140, disabled=True, margin=0,
        )  # fmt: skip
        self.spec_btn = pn.widgets.FileDownload(
            label="Export spectrum CSV (DRTtools)", filename="spectrum.csv", callback=lambda: self._payload("spectrum"),
            button_type="default", width=250, disabled=True, margin=0,
        )  # fmt: skip
        self.row = pn.Row(self.drt_btn, self.spec_btn, styles={"gap": "10px", "flex-wrap": "wrap", "min-width": "0"}, margin=(8, 0, 0, 0))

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
    """Card with the DRT plot, spectrum selection, lambda controls and the expanded-view helpers."""

    def __init__(self, view: Any, card_css: str, wrapper_css: str) -> None:
        self.view = view
        self.mode = "All"
        self.single_idx = 1
        self.pick_spec = ""
        self.entries: dict[str, DRTEntry] = {}
        self.shown_ids: list[str] = []
        self.items: list[dict[str, Any]] = []
        self.not_found_labels: list[str] = []  # shown spectra whose λ criterion found no interior optimum
        self._token = 0
        self._computing = False
        self._has_computed = False
        self._card_css = card_css
        self._wrapper_css = wrapper_css

        self.mode_btn = pn.widgets.RadioButtonGroup(
            name="DRT spectra", options=["All", "One", "Pick..."], value="All", button_type="default",
            width=170, stylesheets=[TOGGLE_BUTTON_GROUP_CSS],
        )  # fmt: skip
        self.prev_btn = pn.widgets.Button(name="‹", width=36, height=36, css_classes=["kabal-stepper-btn"])
        self.next_btn = pn.widgets.Button(name="›", width=36, height=36, css_classes=["kabal-stepper-btn"])
        self.stepper_label = pn.pane.HTML("", margin=(6, 0, 0, 0))
        self.stepper_box = pn.Row(
            self.prev_btn, self.stepper_label, self.next_btn, visible=False,
            styles={"align-items": "center", "gap": "6px"}, margin=0,
        )  # fmt: skip
        self.pick_input = pn.widgets.TextInput(placeholder="e.g. 1, 2 or 1-3", width=120, visible=False, margin=0)

        self.compute_btn = pn.widgets.Button(name="Compute DRT", button_type="primary", width=120, margin=(0, 0, 0, 0))
        self.status = pn.pane.HTML("", margin=(6, 0, 0, 0), styles={"font-size": "12px", "color": "#5b5e64"})

        self.lambda_sel = pn.widgets.Select(name="λ selection", options=list(LAMBDA_MODE_LABELS), value="GCV + tol", width=110, margin=0)
        self.lambda_input = pn.widgets.TextInput(name="λ (e.g. 3e-5)", placeholder="3e-5", width=120, visible=False, margin=0)
        self.criterion_tip = pn.widgets.TooltipIcon(value=CRITERION_TOOLTIP, visible=False, margin=(18, 0, 0, 0))
        self.same_lambda_chk = pn.widgets.Checkbox(name="Same λ for all spectra", value=True, visible=False, margin=(18, 0, 0, 0))
        self.same_lambda_tip = pn.widgets.TooltipIcon(value=SAME_LAMBDA_TIP, visible=False, margin=(18, 0, 0, 0))
        self.sens_chk = pn.widgets.Checkbox(name="Sensitivity (λ/10, ×10)", value=True, margin=(18, 0, 0, 0))
        self.sens_tip = pn.widgets.TooltipIcon(value=SENSITIVITY_TOOLTIP, margin=(18, 0, 0, 0))
        self.peaks_chk = pn.widgets.Checkbox(name="Peaks", value=True, margin=(18, 0, 0, 0))
        self.readout = pn.pane.HTML("", margin=(6, 0, 0, 0), styles={"font-size": "12px", "color": "#1c1d1f"})

        # Lin-KK controls: mirrors of the EIS card options (one shared state, see _mirror_* below)
        self._kk_lock = False
        self.kk_thr_btn = pn.widgets.RadioButtonGroup(
            name="KK threshold", options=THRESHOLD_LABELS, value="1 %", button_type="default",
            stylesheets=[TOGGLE_BUTTON_GROUP_CSS], width=270,
        )  # fmt: skip
        self.kk_exclude_chk = pn.widgets.Checkbox(name="Exclude KK-flagged points", value=False, margin=(4, 0, 0, 0))
        self.kk_used = pn.pane.HTML("", margin=(6, 0, 0, 0), styles={"font-size": "12px", "color": "#1c1d1f"})
        self.kk_link = pn.widgets.Button(name="view residuals", button_type="light", width=105, margin=(0, 0, 0, 0))

        self.pane = pn.pane.Plotly(
            sizing_mode="stretch_both", visible=False,
            styles={"width": "100%", "height": "100%", "margin": "0 auto"},
            config={"responsive": True, "scrollZoom": False, "displayModeBar": "hover"},
        )  # fmt: skip
        self.hint = pn.pane.HTML(EMPTY_HINT.format(msg="Click <b>&nbsp;Compute DRT&nbsp;</b> to analyse the shown spectra."), visible=True)

        # expanded-view side box (criterion curve + all parameters)
        self.exp_mode_btn = pn.widgets.RadioButtonGroup(
            name="DRT spectra", options=["All", "One", "Pick..."], value="All", button_type="default",
            width=250, stylesheets=[TOGGLE_BUTTON_GROUP_CSS],
        )  # fmt: skip
        self.exp_prev_btn = pn.widgets.Button(name="‹", width=36, height=36, css_classes=["kabal-stepper-btn"])
        self.exp_next_btn = pn.widgets.Button(name="›", width=36, height=36, css_classes=["kabal-stepper-btn"])
        self.exp_stepper_label = pn.pane.HTML(
            "", margin=0, sizing_mode="stretch_width",
            styles={"min-width": "0", "white-space": "normal", "word-break": "break-word"},
        )  # fmt: skip
        self.exp_stepper_box = pn.Row(
            self.exp_prev_btn, self.exp_next_btn, self.exp_stepper_label, visible=False, sizing_mode="stretch_width",
            styles={"align-items": "center", "gap": "6px", "flex-wrap": "wrap", "min-width": "0"}, margin=0,
        )  # fmt: skip
        self.exp_pick_input = pn.widgets.TextInput(placeholder="e.g. 1, 2 or 1-3", width=250, visible=False, margin=0)
        self.exp_spectrum_sel = pn.widgets.Select(name="Details of", options=[], width=250, margin=0)
        self.exp_kk_pane = pn.pane.Plotly(
            sizing_mode="stretch_both", styles={"width": "100%", "height": "100%"},
            config={"responsive": True, "scrollZoom": False, "displayModeBar": "hover"},
        )  # fmt: skip
        self.exp_kk_wrapper = pn.Column(
            self.exp_kk_pane,
            css_classes=["kabal-expanded-plot-wrapper", "kabal-drt-kk-wrapper"],
            visible=False,
            styles={"display": "none", "aspect-ratio": "1 / 1", "box-sizing": "border-box", "margin": "auto"},
            margin=0,
        )  # fmt: skip
        self.exp_criterion_pane = pn.pane.Plotly(
            height=300, sizing_mode="stretch_width",
            config={"responsive": True, "scrollZoom": False, "displayModeBar": False},
        )  # fmt: skip
        self.exp_params = pn.pane.HTML("", sizing_mode="stretch_width")
        self.exp_box = pn.Column(
            pn.pane.HTML("<div style='font-size:13px; font-weight:600; color:#1c1d1f;'>DRT spectra</div>", margin=0),
            self.exp_mode_btn, self.exp_stepper_box, self.exp_pick_input,
            pn.pane.HTML("<div style='font-size:13px; font-weight:600; color:#1c1d1f;'>DRT details</div>", margin=0),
            self.exp_spectrum_sel, self.exp_criterion_pane, self.exp_params,
            visible=False, sizing_mode="stretch_width", css_classes=["kabal-drt-exp-box"],
            styles={"display": "none", "flex-direction": "column", "gap": "10px"},
        )  # fmt: skip

        self.exports = ExportButtons(self._export_context)
        self.card = self._build_card()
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

    def _build_card(self) -> pn.Column:
        title = pn.pane.HTML(
            "<h2 style='margin:0; font-size:17px; font-weight:600; color:#1c1d1f; white-space:nowrap;'>"
            "Distribution of Relaxation Times (DRT)</h2>",
            align="center", margin=0, css_classes=["kabal-plot-card-title"],
        )  # fmt: skip
        self.expand_btn = pn.widgets.Button(
            name="⤢ Expand", button_type="default", width=85, css_classes=["kabal-expand-btn"],
            styles={"font-size": "14px", "font-weight": "500", "color": "#1f3a5f", "background": "transparent",
                    "border": "none", "cursor": "pointer", "padding": "4px 8px"},
            align="center", margin=0,
        )  # fmt: skip
        header = pn.Row(
            title, pn.Spacer(sizing_mode="stretch_width"), self.expand_btn,
            sizing_mode="stretch_width",
            styles={"align-items": "center", "justify-content": "space-between", "flex-wrap": "wrap", "min-width": "0", "gap": "16px", "width": "100%", "min-height": "36px"},
            margin=(0, 0, 8, 0), css_classes=["kabal-plot-card-header"],
        )  # fmt: skip
        row1 = pn.Row(
            self.mode_btn, self.stepper_box, self.pick_input, self.compute_btn, self.status,
            sizing_mode="stretch_width",
            styles={"align-items": "center", "gap": "10px", "flex-wrap": "wrap", "min-width": "0", "padding": "2px 0 6px 0"},
            margin=(0, 0, 4, 0), css_classes=["kabal-drt-card-params-row"],
        )  # fmt: skip
        row2 = pn.Row(
            self.lambda_sel, self.criterion_tip, self.lambda_input, self.same_lambda_chk, self.same_lambda_tip, self.sens_chk, self.sens_tip, self.peaks_chk,
            self.readout,
            sizing_mode="stretch_width",
            styles={"align-items": "center", "gap": "10px", "flex-wrap": "wrap", "min-width": "0", "padding": "0 0 6px 0"},
            margin=(0, 0, 8, 0), css_classes=["kabal-drt-card-lambda-row"],
        )  # fmt: skip
        row_kk = pn.Row(
            self.kk_thr_btn, self.kk_exclude_chk, self.kk_used, self.kk_link,
            sizing_mode="stretch_width",
            styles={"align-items": "center", "gap": "10px", "flex-wrap": "wrap", "min-width": "0", "padding": "0 0 6px 0"},
            margin=(0, 0, 4, 0), css_classes=["kabal-drt-card-kk-row"],
        )  # fmt: skip
        wrapper = pn.Column(
            self.hint, self.pane,
            sizing_mode="stretch_width",
            css_classes=["kabal-plot-wrapper", "kabal-eis-wrapper", "kabal-drt-wrapper"],
            stylesheets=[self._wrapper_css],
            styles={"aspect-ratio": "1 / 1", "width": "100%", "max-width": "100%", "margin": "0 auto", "position": "relative",
                    "overflow": "hidden", "box-sizing": "border-box", "flex-shrink": "0"},
        )  # fmt: skip
        return pn.Column(
            header, row1, row2, row_kk, wrapper, self.exports.row,
            sizing_mode="stretch_width",
            css_classes=["kabal-drt-card"],
            stylesheets=[self._card_css],
            visible=False,
            styles={"flex": "1 1 0", "flex-shrink": "0", "width": "calc(50% - 7px)", "min-width": "0", "display": "flex",
                    "flex-direction": "column", "background": "#ffffff", "border": "1px solid #e3e1dc",
                    "border-radius": "12px", "padding": "8px 12px 10px 12px", "box-sizing": "border-box",
                    "margin-bottom": "0px", "overflow": "visible", "height": "auto"},
        )  # fmt: skip

    def _wire(self) -> None:
        self.mode_btn.param.watch(self._on_mode, "value")
        self.pick_input.param.watch(self._on_pick, "value")
        self.prev_btn.on_click(lambda _e: self._step(-1))
        self.next_btn.on_click(lambda _e: self._step(1))
        self.compute_btn.on_click(lambda _e: self.compute())
        self.lambda_sel.param.watch(self._on_lambda_mode, "value")
        for w in (self.lambda_input, self.same_lambda_chk):
            w.param.watch(lambda _e: self.refresh(), "value")
        for w in (self.sens_chk, self.peaks_chk):
            w.param.watch(lambda _e: self._redraw(), "value")
        self.exp_spectrum_sel.param.watch(lambda _e: self._fill_exp_details(), "value")
        # expanded-view selector mirrors the card selector (assigning an equal value does not re-trigger)
        self.exp_mode_btn.param.watch(lambda e: setattr(self.mode_btn, "value", e.new), "value")
        self.exp_pick_input.param.watch(lambda e: setattr(self.pick_input, "value", e.new), "value")
        self.exp_prev_btn.on_click(lambda _e: self._step(-1))
        self.exp_next_btn.on_click(lambda _e: self._step(1))
        # KK controls: mirror <-> the EIS card options panel
        panel = self.view._kk_panel
        self.kk_thr_btn.param.watch(self._on_kk_mirror, "value")
        self.kk_exclude_chk.param.watch(self._on_kk_mirror, "value")
        for w in (panel.threshold_btn, panel.exclude_chk, panel.custom_input):
            w.param.watch(self._mirror_from_panel, "value")
        self._mirror_from_panel()
        self.kk_link.on_click(lambda _e: setattr(self.view._card_eis_type_btn, "value", "KK"))
        self.expand_btn.on_click(lambda _e: self.view._expand_plot("drt", "Distribution of Relaxation Times (DRT)"))

    # ------------------------------------------------------------------ selection

    def shown_specs(self) -> list[Any]:
        """Spectra shown, by the same All / One / Pick rule as the EIS card."""
        specs = list(self.view.eis_spectra)
        n = len(specs)
        if n == 0:
            return []
        if self.mode == "All":
            return specs
        if self.mode == "One":
            idx = max(1, min(self.single_idx, n))
            return [specs[idx - 1]]
        if not self.pick_spec:
            return specs[: min(5, n)]
        idxs = parse_cycle_spec(self.pick_spec, list(range(1, n + 1)))
        chosen = [specs[i - 1] for i in idxs if 1 <= i <= n]
        return chosen or specs[:1]

    def label_of(self, spec: Any) -> str:
        """Physical label of a spectrum (shared with the EIS card)."""
        lbl = self.view._eis_derived_labels.get(spec.spectrum_id)
        return lbl or f"Spectrum #{spec.spectrum_index}"

    def _on_mode(self, event: Any) -> None:
        self.mode = event.new
        self.stepper_box.visible = self.exp_stepper_box.visible = event.new == "One"
        self.pick_input.visible = self.exp_pick_input.visible = event.new == "Pick..."
        self.exp_mode_btn.value = event.new
        self.refresh()

    def _on_pick(self, event: Any) -> None:
        self.pick_spec = event.new.strip()
        self.exp_pick_input.value = event.new
        self.refresh()

    # ------------------------------------------------------------------ KK controls (shared state)

    def _mirror_from_panel(self, _event: Any = None) -> None:
        """EIS-card options changed: show the same threshold / exclusion here."""
        panel = self.view._kk_panel
        self._kk_lock = True
        try:
            self.kk_thr_btn.value = panel.threshold_btn.value
            self.kk_exclude_chk.value = panel.exclude_chk.value
        finally:
            self._kk_lock = False

    def _on_kk_mirror(self, _event: Any) -> None:
        """Changed here: push into the EIS card options panel (which persists it and re-renders)."""
        if self._kk_lock:
            return
        panel = self.view._kk_panel
        self._kk_lock = True
        try:
            panel.exclude_chk.value = bool(self.kk_exclude_chk.value)
            panel.threshold_btn.value = self.kk_thr_btn.value
        finally:
            self._kk_lock = False

    def on_kk_changed(self) -> None:
        """Threshold or exclusion changed: the DRT input changed, so recompute (cache keyed by input hash)."""
        if self._has_computed and self.view.eis_spectra:
            self.compute()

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
                used += n_pass if opts.exclude_flagged else kk.n_points
        except Exception as exc:
            logger.exception("Lin-KK failed while counting points")
            return f"Lin-KK unavailable: {html.escape(str(exc))}"
        text = f"<b>{used} of {total} points used</b>"
        if not opts.exclude_flagged and flagged:
            text += f" ({flagged} KK-flagged, not excluded)"
        return text + f" · threshold {opts.threshold_pct:g} %"

    def kk_figure(self) -> Any:
        """Lin-KK residual figure of the shown spectra (same options as the EIS card)."""
        svc = self.view._ensure_eis_service()
        opts = self.view._kk_panel.opts
        items = []
        if svc is not None:
            by_id = {s.spectrum_id: s for s in self.view.eis_spectra}
            for sid in self.shown_ids:
                if sid not in by_id:
                    continue
                kk = svc.kk(sid, opts)
                items.append({"label": self.label_of(by_id[sid]), "freq": svc.arrays(sid)[0], "res_re": kk.res_re_pct, "res_im": kk.res_im_pct})
        ids_key = ",".join(self.shown_ids)
        return build_kk_figure(
            items, opts.threshold_pct, show_grid=self.view.show_grid, uirevision=f"drt-kk|{ids_key}|{opts.threshold_pct}"
        )

    def _step(self, delta: int) -> None:
        n = len(self.view.eis_spectra)
        new = max(1, min(self.single_idx + delta, n))
        if new != self.single_idx:
            self.single_idx = new
            self.refresh()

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
        n_all = len(view.eis_spectra)
        idx = max(1, min(self.single_idx, max(n_all, 1)))
        label = self.label_of(view.eis_spectra[idx - 1]) if n_all else ""

        def _ui() -> None:
            self.card.visible = has
            self.same_lambda_chk.visible = len(specs) > 1 and self.lambda_sel.value != "Manual"
            self.same_lambda_tip.visible = self.same_lambda_chk.visible
            self.sens_chk.disabled = len(specs) != 1  # sensitivity curves are drawn for a single spectrum only
            step_html = (
                f"<span style='font-family:\"IBM Plex Mono\", monospace; font-size:13px; font-weight:500; "
                f"padding:0 4px;'>{idx} of {n_all}: {html.escape(label)}</span>"
            )
            self.stepper_label.object = step_html
            self.exp_stepper_label.object = step_html.replace("font-size:13px;", "font-size:12px; white-space:normal;")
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
            self._redraw()
            self._set(self.status, "object", f"{len(entries)} of {len(self.shown_ids)} computed (cached)")
        else:
            self.entries = {}
            self._show_empty(None)
            self._set(self.status, "object", f"Not computed — {len(self.shown_ids)} spectra shown")
            if self._has_computed and view.expanded_plot_key == "drt":
                self.compute()  # expanded view: changing the selection computes (cache first)

    def _show_empty(self, msg: str | None) -> None:
        def _ui() -> None:
            self.pane.visible = False
            self.hint.visible = True
            self.hint.object = EMPTY_HINT.format(
                msg=html.escape(msg) if msg else "Click <b>&nbsp;Compute DRT&nbsp;</b> to analyse the shown spectra."
            )
            self.readout.object = ""

        _safe_execute(_ui)
        self.exports.update()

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
            try:
                return "ok", svc.drt(ids, kk_opts, d_opts, compute=True)
            except Exception as exc:
                logger.exception("DRT computation failed")
                return "error", str(exc)

        def _done(result: tuple[str, Any]) -> None:
            if token != self._token:
                return
            self._computing = False
            kind, payload = result
            if kind == "error":
                self.entries = {}
                self._show_empty(f"DRT failed: {payload}")
                self.status.object = f"<span style='color:#b91c1c;'>DRT failed: {html.escape(str(payload))}</span>"
                return
            self.shown_ids = ids
            self.entries = {sid: e for sid, e in payload.items() if sid in ids}
            self._has_computed = True
            self._redraw()
            self.status.object = f"{len(payload)} of {len(ids)} computed"

        run_busy(_task, on_done=_done, label="Computing DRT…")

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
        fig = build_drt_figure(
            items,
            show_sensitivity=bool(self.sens_chk.value),
            show_peaks=bool(self.peaks_chk.value),
            show_grid=self.view.show_grid,
            uirevision=uirev,
        )
        first = self.entries[self.shown_ids[0]].result if self.shown_ids and self.shown_ids[0] in self.entries else None
        if first is not None:
            if n > 1 and all(e.result.lambda_criterion == "manual" for e in self.entries.values()) and self.lambda_sel.value != "Manual":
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
            self.pane.visible = True
            self.hint.visible = False
            self.readout.object = readout
            self.kk_used.object = self.kk_summary_text()
            if self.view.expanded_plot_key == "drt":
                self.view._expanded_plot_pane.object = fig
                self.fill_expanded()

        _safe_execute(_ui)
        self.exports.update()

    # ------------------------------------------------------------------ expanded view

    def fill_expanded(self) -> None:
        """Fill the expanded side box: criterion curve with the λ in use and every parameter."""
        labels = {it["spectrum_id"]: it["label"] for it in self.items}
        self.exp_spectrum_sel.options = {lbl: sid for sid, lbl in labels.items()}
        if labels and self.exp_spectrum_sel.value not in labels:
            self.exp_spectrum_sel.value = next(iter(labels))
        self._fill_exp_details()
        self.exp_kk_pane.object = self.kk_figure()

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
                search, entry.result.lam, label, show_grid=self.view.show_grid, uirevision=f"crit|{sid}", result=entry.result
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
