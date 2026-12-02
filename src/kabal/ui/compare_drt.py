"""DRT overlay of the Compare view (Phase 9b.1 item 5, Phase 9c): Dashboard card and One-plot DRT plot type.

Overlays the DRT of the spectra selected for the compared experiments, by the same spectrum rule as
the Compare Nyquist plot, with one lambda for all of them (the median of the per-spectrum optima)
so that differences between curves are not regularisation artefacts. Colours are per experiment.
"""

from __future__ import annotations

import html
import logging
from typing import Any

import panel as pn

from kabal.core.analysis.drt import CRITERION_TOOLTIP
from kabal.core.analysis.drt_tracking import EvoGroup, TrackName
from kabal.storage.eis_analysis import DRTOptions, EISAnalysisService, KKOptions
from kabal.ui.app_style import StyledPlotly
from kabal.ui.busy import _safe_execute, run_busy
from kabal.ui.drt_card import EMPTY_HINT, LAMBDA_MODE_LABELS, OUTDATED_MSG, SAME_LAMBDA_TIP, ExportButtons
from kabal.ui.drt_evolution import KIND_OF_VIEW, EvolutionControls, build_series, group_meta
from kabal.ui.drt_progress import cancelled_message, compute_drt_task
from kabal.ui.eis_analysis_plots import build_drt_figure, lambda_readout
from kabal.ui.kk_panel import (
    COMPACT_BUTTONS_CSS,
    EXCLUDE_MODE_LABELS,
    THRESHOLD_TIP,
    exclusion_counts_html,
    format_threshold,
)
from kabal.ui.properties_sidebar import TOGGLE_BUTTON_GROUP_CSS

logger = logging.getLogger(__name__)


class CompareDRTCard:
    """DRT overlay of the compared experiments: a Dashboard card and the One-plot "DRT" plot type.

    The controls and the export buttons are shown in exactly one place at a time (``attach``): inside the
    Dashboard card, or in the One-plot DRT card. Both use the same state, the same spectrum rule as the
    Compare Nyquist plot and, by default, one λ for all spectra.
    """

    def __init__(self, view: Any, card_css: str, wrapper_css: str) -> None:
        self.view = view
        self.entries: dict[str, Any] = {}
        self.items: list[dict[str, Any]] = []
        self.selection: list[dict[str, Any]] = []
        self._token = 0
        self._computing = False
        self._service: EISAnalysisService | None = None
        self._service_catalog: Any = None
        self.fig: Any = (
            None  # the last DRT overlay figure (None when not computed): the Dashboard card and Overlay view
        )
        self.evo_fig: Any = None  # the last Cascade / Heatmap / Peak tracking figure (One plot only)
        self._notify = True
        self.where = "dash"
        self._has_computed = False
        self._kk_outdated = False  # the Lin-KK exclusion changed since the last computation (no cached result for it)
        self._thr = 1.0  # the last valid threshold of the field (the project's KK threshold)
        self._silent = False

        self.compute_btn = pn.widgets.Button(name="Compute DRT", button_type="primary", width=120, margin=(0, 0, 0, 0))
        self.method_sel = pn.widgets.Select(
            name="Method", options=["TR-RBF"], value="TR-RBF", disabled=True, sizing_mode="stretch_width", margin=0
        )
        self.status = pn.pane.HTML("", margin=(6, 0, 0, 0), styles={"font-size": "12px", "color": "#5b5e64"})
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
            name="Same λ for all spectra", value=True, margin=(4, 0, 0, 0), css_classes=["kabal-same-lambda"]
        )
        self.same_lambda_tip = pn.widgets.TooltipIcon(value=SAME_LAMBDA_TIP, margin=(4, 0, 0, 0))
        self.exclude_chk = pn.widgets.Checkbox(name="Exclude KK-flagged points", value=False, margin=(4, 0, 0, 0))
        # 2026-12-02: the exclusion criterion, explicit and editable (the project's KK threshold, shared with the Experiment view)
        self.threshold_input = pn.widgets.TextInput(
            value=format_threshold(self._thr), width=64, margin=0, css_classes=["kabal-kk-threshold"]
        )
        self.threshold_tip = pn.widgets.TooltipIcon(value=THRESHOLD_TIP, margin=(0, 0, 0, 4))
        self.mode_btn = pn.widgets.RadioButtonGroup(
            name="Remove", options=list(EXCLUDE_MODE_LABELS), value="Only from the ends", button_type="default",
            stylesheets=[TOGGLE_BUTTON_GROUP_CSS, COMPACT_BUTTONS_CSS], sizing_mode="stretch_width",
            css_classes=["kabal-kk-exclude-mode"], margin=0,
        )  # fmt: skip
        self.kk_error = pn.pane.HTML("", margin=0, visible=False, styles={"color": "#b91c1c", "font-size": "12px"})
        self.count_pane = pn.pane.HTML(
            "", margin=0, visible=False, css_classes=["kabal-kk-excluded-count"],
            styles={"font-size": "12px", "color": "#5b5e64"},
        )  # fmt: skip
        self.peaks_chk = pn.widgets.Checkbox(name="Peaks", value=False, margin=(4, 0, 0, 0))
        self.readout = pn.pane.HTML("", margin=(6, 0, 0, 0), styles={"font-size": "12px", "color": "#1c1d1f"})

        self.pane = StyledPlotly(
            style_group="compare", kind_fn=lambda: KIND_OF_VIEW.get(self.evo.view_sel.value, "drt_overlay"), style_label="DRT",
            sizing_mode="stretch_both", visible=False, margin=0,  # margin=0: see CompareView._one_plot_pane
            styles={"width": "100%", "height": "100%", "margin": "0 auto"},
            config={"responsive": True, "scrollZoom": False, "displayModeBar": "hover"},
        )  # fmt: skip
        self.hint = pn.pane.HTML(
            EMPTY_HINT.format(msg="Click <b>&nbsp;Compute DRT&nbsp;</b> to overlay the selected spectra.")
        )
        self.exports = ExportButtons(self._export_context)
        self.evo = EvolutionControls(self._on_evo_change, compare=True)
        self.evo.controls.visible = False  # the evolution views live in the One-plot card only

        title = pn.pane.HTML(
            "<h3 style='margin:0; font-size:14px; font-weight:600; color:#1c1d1f; line-height:30px;'>"
            "Distribution of Relaxation Times (DRT)</h3>"
        )
        wrapper = pn.Column(
            self.hint, self.pane,
            sizing_mode="stretch_width",
            css_classes=["kabal-dashboard-plot-wrapper"],
            stylesheets=[wrapper_css],
            styles={"aspect-ratio": "1 / 1", "width": "100%", "max-width": "100%", "height": "auto", "margin": "0 auto",
                    "position": "relative", "overflow": "hidden", "box-sizing": "border-box", "flex-shrink": "0"},
            margin=0,
        )  # fmt: skip
        self.mode_row = pn.Row(
            pn.pane.HTML("<span style='font-size:12px;'>Remove:</span>", margin=0), self.mode_btn,
            sizing_mode="stretch_width", visible=False, styles={"align-items": "center", "gap": "6px", "min-width": "0"}, margin=0,
        )  # fmt: skip
        self.kk_rule_box = pn.Column(
            pn.Row(
                pn.pane.HTML("<span style='font-size:12px;'>|KK residual| &gt;</span>", margin=0), self.threshold_input,
                pn.pane.HTML("<span style='font-size:12px;'>%</span>", margin=0), self.threshold_tip,
                styles={"align-items": "center", "gap": "6px"}, margin=0,
            ),
            self.mode_row,
            self.kk_error,
            sizing_mode="stretch_width", css_classes=["kabal-kk-rule"], styles={"gap": "6px"}, margin=0,
        )  # fmt: skip
        # the order and widths of the DRT section of the Experiment EIS workspace (DRTCard._build_controls)
        self.controls = pn.Column(
            pn.Row(self.compute_btn, self.status, styles={"align-items": "center", "gap": "8px", "flex-wrap": "wrap", "min-width": "0"}, margin=0),
            self.evo.controls,
            self.method_sel,
            pn.Row(self.lambda_sel, self.criterion_tip, sizing_mode="stretch_width", styles={"align-items": "flex-end", "gap": "4px", "min-width": "0"}, margin=0),
            self.lambda_input,
            pn.Row(self.same_lambda_chk, self.same_lambda_tip, styles={"align-items": "center", "gap": "4px", "min-width": "0"}, margin=0),
            self.exclude_chk,
            self.count_pane,
            self.kk_rule_box,
            self.peaks_chk,
            self.readout,
            sizing_mode="stretch_width", css_classes=["kabal-drt-controls"], styles={"gap": "10px", "min-width": "0"}, margin=0,
        )  # fmt: skip
        self.dash_controls_slot = pn.Column(self.controls, sizing_mode="stretch_width", margin=0)
        self.dash_exports_slot = pn.Column(self.exports.row, sizing_mode="stretch_width", margin=0)
        self.one_controls_slot = pn.Column(sizing_mode="stretch_width", styles={"min-width": "0"}, margin=0)
        self.one_exports_slot = pn.Column(sizing_mode="stretch_width", styles={"min-width": "0"}, margin=0)
        self.card = pn.Column(
            title, self.dash_controls_slot, wrapper, self.dash_exports_slot,
            sizing_mode="stretch_width",
            css_classes=["kabal-dashboard-card", "kabal-plot-card", "kabal-compare-drt-card"],
            stylesheets=[card_css],
            visible=False,
            styles={"flex": "0 0 auto", "flex-shrink": "0", "width": "100%", "min-width": "0", "box-sizing": "border-box",
                    "background": "#ffffff", "border": "1px solid #e3e1dc", "border-radius": "12px",
                    "padding": "8px 12px 10px 12px", "overflow": "visible", "height": "auto", "display": "flex",
                    "flex-direction": "column"},
            margin=0,
        )  # fmt: skip

        self.compute_btn.on_click(lambda _e: self.compute())
        self.lambda_sel.param.watch(self._on_lambda_mode, "value")
        for w in (self.lambda_input, self.same_lambda_chk):
            w.param.watch(lambda _e: self.refresh(), "value")
        for w in (self.exclude_chk, self.threshold_input, self.mode_btn):
            w.param.watch(self._on_kk_change, "value")
        self.peaks_chk.param.watch(lambda _e: self._redraw(), "value")

    # ------------------------------------------------------------------ helpers

    def attach(self, where: str) -> None:
        """Show the controls and exports in the Dashboard card (``"dash"``) or the One-plot card (``"one"``)."""
        if where == self.where:
            return
        self.where = where
        self.evo.controls.visible = where == "one"
        if where != "one" and not self.evo.is_overlay:
            self.evo.view_sel.value = "Overlay"  # the Dashboard card shows the overlay only
        if where == "one":
            self.dash_controls_slot.objects, self.dash_exports_slot.objects = [], []
            self.one_controls_slot.objects, self.one_exports_slot.objects = [self.controls], [self.exports.row]
        else:
            self.one_controls_slot.objects, self.one_exports_slot.objects = [], []
            self.dash_controls_slot.objects, self.dash_exports_slot.objects = [self.controls], [self.exports.row]

    def one_plot_figure(self) -> Any:
        """Figure of the One-plot DRT: the overlay, or the chosen evolution view (None when not computed)."""
        return self.fig if self.evo.is_overlay else self.evo_fig

    def _build_evo_fig(self) -> None:
        """Figure of the chosen evolution view (One plot only; None for the overlay)."""
        if self.where == "one" and not self.evo.is_overlay:
            exp_key = ",".join(sorted(self.view.selected_experiment_ids))
            self.evo_fig = self.evo.figure(
                self.evo_groups(), self._names_for,
                show_peaks=bool(self.peaks_chk.value), show_grid=self.view.show_grid,
                uirevision=f"{exp_key}|drt-evo|{self.evo.view}|{len(self.items)}|{self.evo.track_x_sel.value}|{self.evo.x_sel.value}",
            )  # fmt: skip
            self.evo.update_exports("kabal_compare")
        else:
            self.evo_fig = None

    def set_plot_width(self, width_px: float) -> None:
        """The measured width of the plot domain of the One-plot figure: redraw the multi-panel views with matching spacing.

        Only the evolution figure is rebuilt and handed to the plot pane (a full redraw of the One plot is far slower
        with real data and nothing else depends on the width).
        """
        old = self.evo.plot_width_px
        if old is not None and abs(old - width_px) <= 2:
            return
        self.evo.plot_width_px = float(width_px)
        if self.where == "one" and self.evo.view in ("Cascade", "Heatmap") and self.entries:
            self._build_evo_fig()
            if self.evo_fig is not None:
                self.view._show_one_plot_figure(self.evo_fig)

    def _on_evo_change(self) -> None:
        """The view or one of its options changed."""
        need = self.evo.needs_same_lambda
        if need and not self.same_lambda_chk.value:
            self.same_lambda_chk.value = True
        self.same_lambda_chk.disabled = need
        self.same_lambda_tip.disabled = need
        if self.entries:
            self._redraw()
        else:
            self._changed()

    def _names_for(self, experiment_id: str) -> list[TrackName]:
        catalog = self.view.catalog
        return catalog.get_drt_track_names(experiment_id) if catalog is not None else []

    def evo_groups(self) -> list[EvoGroup]:
        """One group per compared experiment, in the order of the selection (colour = experiment colour)."""
        from types import SimpleNamespace

        groups: list[EvoGroup] = []
        by_exp: dict[str, list[dict[str, Any]]] = {}
        for sel in self.selection:
            by_exp.setdefault(sel["experiment_id"], []).append(sel)
        kk = self.kk_options()
        for eid, sels in by_exp.items():
            sels = [s for s in sels if s["spectrum_id"] in self.entries]
            specs = [
                SimpleNamespace(
                    spectrum_id=s["spectrum_id"],
                    time_s=s["time_s"],
                    e_dc_V=s["e_dc_V"],
                    spectrum_index=s["spectrum_index"],
                )
                for s in sels
            ]
            entries = {s["spectrum_id"]: self.entries[s["spectrum_id"]] for s in sels}
            labels = {s["spectrum_id"]: s["spec_desc"] for s in sels}
            shown = labels  # the panel / track title names the experiment: labels stay short
            groups.append(
                EvoGroup(
                    eid,
                    sels[0]["experiment_name"] if sels else eid,
                    build_series(specs, labels, entries, shown),
                    sels[0]["color"] if sels else None,
                    group_meta(entries, kk),
                )
            )
        return groups

    def _changed(self) -> None:
        """Tell the Compare view that the figure changed (it redraws the One-plot DRT)."""
        if self._notify:
            self.view._on_drt_changed()

    def service(self) -> EISAnalysisService | None:
        """Lin-KK/DRT service of the current catalog."""
        catalog = self.view.catalog
        if catalog is None:
            return None
        if self._service is None or self._service_catalog is not catalog:
            self._service = EISAnalysisService(catalog)
            self._service_catalog = catalog
        return self._service

    def _export_context(self) -> dict[str, Any] | None:
        """Data for the export buttons (None when nothing is computed)."""
        svc = self.service()
        if svc is None or self.view.catalog is None or not self.entries:
            return None
        selection = [s for s in self.selection if s["spectrum_id"] in self.entries]
        return {
            "catalog": self.view.catalog,
            "service": svc,
            "selection": selection,
            "entries": {s["spectrum_id"]: self.entries[s["spectrum_id"]] for s in selection},
            "kk_opts": self.kk_options(),
            "stem": "kabal_compare",
        }

    def kk_options(self) -> KKOptions:
        """KK options for the DRT input: the threshold field (the project's KK threshold), the exclusion and its mode.

        One setting for every spectrum (with or without "Same λ for all spectra").
        """
        return KKOptions(
            threshold_pct=self._thr, exclude_flagged=bool(self.exclude_chk.value),
            exclude_mode=EXCLUDE_MODE_LABELS[self.mode_btn.value],
        )  # fmt: skip

    def _sync_threshold(self) -> None:
        """Show the project's KK threshold (it may have been changed in the Experiment view)."""
        catalog = self.view.catalog
        if catalog is None:
            return
        try:
            thr = float(catalog.get_kk_threshold_pct())
        except Exception:
            logger.exception("Could not read the KK threshold")
            return
        if thr != self._thr:
            self._thr = thr
            if self.exclude_chk.value and (self._has_computed or self.entries):
                self._kk_outdated = True
            self._silent = True
            try:
                _safe_execute(lambda: setattr(self.threshold_input, "value", format_threshold(thr)))
            finally:
                self._silent = False

    def _on_kk_change(self, _event: Any = None) -> None:
        """Threshold, exclusion or its mode changed: validate, store the threshold, mark a computed DRT outdated."""
        if self._silent:
            return
        self.mode_row.visible = bool(self.exclude_chk.value)
        raw = str(self.threshold_input.value).strip().replace(",", ".")
        try:
            thr = float(raw)
            if not 0 < thr <= 100:
                raise ValueError("threshold must be between 0 and 100 %")
        except ValueError as exc:
            msg = str(exc) if "between" in str(exc) else f"not a number: {raw!r}"
            self.kk_error.object = f"Invalid KK threshold: {html.escape(msg)}"
            self.kk_error.visible = True
            logger.warning("Invalid KK threshold in Compare: %s", msg)
            return
        self.kk_error.visible = False
        if thr != self._thr:
            self._thr = thr
            if self.view.catalog is not None:
                try:
                    self.view.catalog.set_kk_threshold_pct(thr)
                except Exception:
                    logger.exception("Could not save the KK threshold")
        if self._has_computed or self.entries:
            self._kk_outdated = True
        self.refresh()
        hook = getattr(self.view, "_on_kk_exclusion_changed", None)
        if hook is not None:
            hook()  # the Compare Nyquist / Bode draw the excluded points hollow

    def excluded_masks(self, spectrum_ids: list[str]) -> dict[str, Any]:
        """Excluded-point mask per spectrum while the exclusion is on (empty when off; a failed Lin-KK is logged and left out)."""
        svc = self.service()
        opts = self.kk_options()
        if svc is None or not opts.exclude_flagged:
            return {}
        out: dict[str, Any] = {}
        for sid in spectrum_ids:
            try:
                out[sid] = svc.excluded(sid, opts)
            except Exception:
                logger.exception("Lin-KK failed for spectrum %s", sid)
        return out

    def _update_counts(self) -> None:
        """"Excluded 4 of 61 points" (one spectrum) or a compact list per spectrum, while the exclusion is on."""
        if not self.exclude_chk.value or not self.selection:
            _safe_execute(lambda: setattr(self.count_pane, "visible", False))
            return
        svc = self.service()
        if svc is None:
            return
        opts = self.kk_options()
        rows: list[dict[str, Any]] = []
        for sel in self.selection:
            try:
                mask = svc.excluded(sel["spectrum_id"], opts)
                rows.append({"label": sel["label"], "n_excluded": int(mask.sum()), "n_total": len(mask)})
            except Exception as exc:
                logger.exception("Lin-KK failed for spectrum %s", sel["spectrum_id"])
                rows.append({"label": sel["label"], "error": str(exc)})
        text = exclusion_counts_html(rows)

        def _ui() -> None:
            self.count_pane.object = text
            self.count_pane.visible = bool(text)

        _safe_execute(_ui)

    def options(self) -> DRTOptions:
        """Current DRT options; raises ValueError for an invalid manual lambda."""
        mode = LAMBDA_MODE_LABELS[self.lambda_sel.value]
        lam = None
        if mode == "manual":
            try:
                lam = float(self.lambda_input.value.strip())
            except ValueError as exc:
                raise ValueError("enter a positive λ, e.g. 1e-4") from exc
            if not lam > 0:
                raise ValueError("λ must be positive")
        return DRTOptions(lambda_mode=mode, lam=lam, same_lambda=bool(self.same_lambda_chk.value))

    def _on_lambda_mode(self, event: Any) -> None:
        self.lambda_input.visible = event.new == "Manual"
        self.criterion_tip.visible = event.new in ("mGCV", "rGCV")
        self.same_lambda_chk.visible = event.new != "Manual"
        self.same_lambda_tip.visible = event.new != "Manual"
        self.refresh()

    # ------------------------------------------------------------------ refresh / compute

    def refresh(self, notify: bool = True) -> None:
        """Update visibility and show cached results if every selected spectrum is cached."""
        self._notify = notify
        try:
            self._refresh()
        finally:
            self._notify = True

    def _refresh(self) -> None:
        self.selection = self.view._eis_overlay_entries()
        has = bool(self.selection)
        _safe_execute(lambda: setattr(self.card, "visible", has))
        self._sync_threshold()
        self._update_counts()
        if not has or self._computing:
            return
        svc = self.service()
        if svc is None:
            return
        ids = [e["spectrum_id"] for e in self.selection]
        try:
            entries = svc.drt(ids, self.kk_options(), self.options(), compute=False)
        except ValueError as exc:
            self._show_empty(f"Invalid DRT option: {exc}")
            return
        except Exception as exc:
            logger.exception("Reading the DRT cache failed")
            self._show_empty(f"Could not read cached DRT: {exc}")
            return
        if entries and len(entries) == len(ids):
            self.entries = entries
            self._kk_outdated = False
            self._redraw()
            _safe_execute(lambda: setattr(self.status, "object", f"{len(entries)} of {len(ids)} computed (cached)"))
        elif self._kk_outdated:
            self.entries = {}
            self._show_empty(OUTDATED_MSG)
            _safe_execute(lambda: setattr(self.status, "object", f"<span style='color:#b45309;'>{OUTDATED_MSG}</span>"))
        else:
            self.entries = {}
            self._show_empty(None)
            _safe_execute(lambda: setattr(self.status, "object", f"Not computed — {len(ids)} spectra selected"))

    def _show_empty(self, msg: str | None) -> None:
        def _ui() -> None:
            self.pane.visible = False
            self.hint.visible = True
            self.hint.object = EMPTY_HINT.format(
                msg=html.escape(msg) if msg else "Click <b>&nbsp;Compute DRT&nbsp;</b> to overlay the selected spectra."
            )
            self.readout.object = ""

        self.fig = None
        self.evo_fig = None
        _safe_execute(_ui)
        self.exports.update()
        self._changed()

    def compute(self) -> None:
        """Compute (or read from the cache) the DRT of the selected spectra in the background."""
        self.selection = self.view._eis_overlay_entries()
        if not self.selection:
            return
        svc = self.service()
        if svc is None:
            return
        try:
            d_opts = self.options()
        except ValueError as exc:
            self.status.object = f"<span style='color:#b91c1c;'>Invalid λ: {html.escape(str(exc))}</span>"
            return
        kk_opts = self.kk_options()
        ids = [e["spectrum_id"] for e in self.selection]
        self._token += 1
        token = self._token
        self._computing = True
        self.status.object = f"Computing {len(ids)} spectra…"

        def _task() -> tuple[str, Any]:
            return compute_drt_task(svc, ids, kk_opts, d_opts, log_name="Compare DRT computation")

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
            self.entries = payload
            self._has_computed = True
            self._kk_outdated = False
            self._redraw()
            self.status.object = f"{len(payload)} of {len(ids)} computed"

        run_busy(_task, on_done=_done, label="Computing DRT…", cancellable=True)

    # ------------------------------------------------------------------ drawing

    def _redraw(self) -> None:
        if not self.entries:
            return
        items = []
        for sel in self.selection:
            entry = self.entries.get(sel["spectrum_id"])
            if entry is None:
                continue
            r = entry.result
            items.append(
                {
                    "label": sel["label"],
                    "color": sel["color"],
                    "spectrum_id": sel["spectrum_id"],
                    "tau": r.tau,
                    "gamma": r.gamma,
                    "peaks": r.peaks(),
                }
            )
        self.items = items
        exp_key = ",".join(sorted(self.view.selected_experiment_ids))
        fig = build_drt_figure(
            items,
            show_sensitivity=False,
            show_peaks=bool(self.peaks_chk.value),
            show_grid=self.view.show_grid,
            uirevision=f"{exp_key}|drt|{len(items)}|{self.lambda_sel.value}",
        )
        first = next(iter(self.entries.values())).result
        n = len(items)
        if (
            n > 1
            and all(e.result.lambda_criterion == "manual" for e in self.entries.values())
            and self.lambda_sel.value != "Manual"
        ):
            text = f"λ = {first.lam:.2g} (median of {n} optima, {self.lambda_sel.value})"
        else:
            text = lambda_readout(first)

        def _ui() -> None:
            self.pane.object = fig
            self.pane.visible = True
            self.hint.visible = False
            self.readout.object = html.escape(text)

        self.fig = fig
        self._build_evo_fig()
        _safe_execute(_ui)
        self.exports.update()
        self._changed()
