"""Lin-KK options panel and summary helpers for the EIS workspace (Phase 9b.1 item 3, Phase 9c)."""

from __future__ import annotations

import html
import logging
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import panel as pn

from kabal.core.analysis import lin_kk
from kabal.core.analysis.engine import KK_THRESHOLD_CHOICES
from kabal.storage.eis_analysis import KKOptions
from kabal.ui.properties_sidebar import TOGGLE_BUTTON_GROUP_CSS

logger = logging.getLogger(__name__)

FIT_TYPE_LABELS = {"complex (default)": "complex", "imag (stricter)": "imag"}
C0_LABELS = {"Auto": "auto", "On": "on", "Off": "off"}
THRESHOLD_LABELS = [f"{t:g} %" for t in KK_THRESHOLD_CHOICES] + ["Custom"]
#: The active button of a toggle group gets a check mark, which widens it: let the buttons shrink so the group fits its panel.
COMPACT_BUTTONS_CSS = """
.bk-btn-group button, .bk-btn-group .bk-btn { padding-left: 4px !important; padding-right: 4px !important; min-width: 0 !important; flex: 1 1 auto !important; }
"""


def c0_evidence_text(info: dict[str, Any]) -> str:
    """Why the series C0 was switched on or off (design doc 2.4), from ``KKResult.c0_info``."""
    mode = info.get("mode", "auto")
    resolved = bool(info.get("resolved"))
    if mode != "auto":
        return f"{'On' if resolved else 'Off'} (set by user)"
    state = "On" if resolved else "Off"
    parts = [
        f"phase ratio −Z″/Z′ = {info['phase_ratio']:.2f} (needs ≥ {lin_kk.CAP_MIN_PHASE_RATIO:g})",
        "LF tail rising" if info.get("tail_rising") else "LF tail not rising",
    ]
    if "fit_gain" in info:
        parts.append(f"fit gain = {info['fit_gain']:.2f} (needs ≥ {lin_kk.CAP_MIN_GAIN:g})")
        parts.append(f"C0 term = {info['cap_term_rel']:.2f} of |Z″| (needs ≥ {lin_kk.CAP_MIN_TERM:g})")
    else:
        parts.append("fit gain not evaluated (shape gates failed)")
    return f"{state} — " + "; ".join(parts)


def kk_summary_html(rows: list[dict[str, Any]], threshold_pct: float, excluded: bool) -> str:
    """Summary lines: ``N of M points pass`` per spectrum (+ total when several)."""
    if not rows:
        return ""
    lines = []
    tot_pass = tot_all = 0
    for r in rows:
        if r.get("error"):
            lines.append(f"<div><b>{html.escape(r['label'])}</b>: Lin-KK failed — {html.escape(str(r['error']))}</div>")
            continue
        tot_pass += r["n_pass"]
        tot_all += r["n_total"]
        lines.append(
            f"<div><b>{html.escape(r['label'])}</b>: {r['n_pass']} of {r['n_total']} points pass "
            f"(|Re|, |Im| ≤ {threshold_pct:g} %) · M = {r['m']}, μ = {r['mu']:.2f}</div>"
        )
    head = ""
    if len(rows) > 1 and tot_all:
        head = f"<div style='font-weight:600;'>{tot_pass} of {tot_all} points pass in total</div>"
    tail = (
        "<div style='color:#64748b;'>Flagged points are excluded from the plots and the DRT.</div>" if excluded else ""
    )
    return head + "".join(lines[:12]) + (f"<div>… {len(lines) - 12} more</div>" if len(lines) > 12 else "") + tail


class KKOptionsPanel:
    """Lin-KK options: threshold + exclusion (``shared_box``), fit type, c and series C0 (``box``). One state (``opts``)."""

    def __init__(self, on_change: Callable[[], None]) -> None:
        self.opts = KKOptions()
        self._on_change = on_change
        self._catalog: Any = None
        self._silent = False

        self.threshold_btn = pn.widgets.RadioButtonGroup(
            name="KK threshold", options=THRESHOLD_LABELS, value="1 %", button_type="default",
            stylesheets=[TOGGLE_BUTTON_GROUP_CSS, COMPACT_BUTTONS_CSS], sizing_mode="stretch_width",
        )  # fmt: skip
        self.custom_input = pn.widgets.TextInput(placeholder="e.g. 3", width=70, visible=False, margin=0)
        self.exclude_chk = pn.widgets.Checkbox(name="Exclude KK-flagged points", value=False, margin=(4, 0, 0, 0))
        self.fit_sel = pn.widgets.Select(
            name="Fit type",
            options=list(FIT_TYPE_LABELS),
            value="complex (default)",
            sizing_mode="stretch_width",
            margin=0,
        )
        self.c_input = pn.widgets.TextInput(
            name="c (μ threshold)", value=f"{lin_kk.DEFAULT_C:g}", sizing_mode="stretch_width", margin=0
        )
        self.c0_btn = pn.widgets.RadioButtonGroup(
            name="Series C0", options=list(C0_LABELS), value="Auto", button_type="default",
            stylesheets=[TOGGLE_BUTTON_GROUP_CSS], sizing_mode="stretch_width",
        )  # fmt: skip
        self.evidence = pn.pane.HTML(
            "", margin=(2, 0, 0, 0), sizing_mode="stretch_width", styles={"font-size": "12px", "color": "#374151"}
        )
        self.error = pn.pane.HTML("", margin=0, visible=False, styles={"color": "#b91c1c", "font-size": "12px"})

        for w in (self.threshold_btn, self.custom_input, self.exclude_chk, self.fit_sel, self.c_input, self.c0_btn):
            w.param.watch(self._changed, "value")

        label = "font-size:12px; font-weight:600; color:#1c1d1f;"
        # shared controls (threshold, exclusion) live in the workspace's shared section ...
        self.shared_box = pn.Column(
            pn.pane.HTML(f"<div style='{label}'>Lin-KK threshold</div>", margin=0),
            self.threshold_btn,
            self.custom_input,
            self.exclude_chk,
            self.error,
            sizing_mode="stretch_width",
            css_classes=["kabal-kk-shared"],
            styles={"gap": "6px"},
            margin=0,
        )  # fmt: skip
        # ... and the model options in the KK tab section
        self.box = pn.Column(
            pn.pane.HTML(f"<div style='{label}'>Lin-KK options</div>", margin=0),
            self.fit_sel,
            self.c_input,
            pn.pane.HTML(f"<div style='{label}'>Series C0</div>", margin=(4, 0, 0, 0)),
            self.c0_btn,
            self.evidence,
            sizing_mode="stretch_width",
            css_classes=["kabal-kk-options"],
            styles={"gap": "6px"},
            margin=0,
        )  # fmt: skip

    # -- state -----------------------------------------------------------------------------

    def attach_catalog(self, catalog: Any) -> None:
        """Load the persisted threshold when the project changes."""
        if catalog is self._catalog:
            return
        self._catalog = catalog
        if catalog is None:
            return
        try:
            self._set_threshold(catalog.get_kk_threshold_pct())
        except Exception:
            logger.exception("Could not load the KK threshold")

    def _set_threshold(self, value: float) -> None:
        self._silent = True
        try:
            label = f"{value:g} %"
            if label in THRESHOLD_LABELS:
                self.threshold_btn.value = label
                self.custom_input.visible = False
            else:
                self.threshold_btn.value = "Custom"
                self.custom_input.value = f"{value:g}"
                self.custom_input.visible = True
            self.opts = replace(self.opts, threshold_pct=float(value))
        finally:
            self._silent = False

    def _changed(self, _event: Any = None) -> None:
        if self._silent:
            return
        self.error.visible = False
        try:
            if self.threshold_btn.value == "Custom":
                self.custom_input.visible = True
                raw = self.custom_input.value.strip()
                thr = float(raw) if raw else self.opts.threshold_pct
            else:
                self.custom_input.visible = False
                thr = float(self.threshold_btn.value.replace("%", "").strip())
            if not 0 < thr <= 100:
                raise ValueError("threshold must be between 0 and 100 %")
            c_val = float(self.c_input.value)
            if not 0 < c_val < 1:
                raise ValueError("c must be between 0 and 1")
        except ValueError as exc:
            self.error.object = f"Invalid KK option: {html.escape(str(exc))}"
            self.error.visible = True
            logger.warning("Invalid KK option: %s", exc)
            return
        new = KKOptions(
            fit_type=FIT_TYPE_LABELS[self.fit_sel.value],
            c=c_val,
            c0_mode=C0_LABELS[self.c0_btn.value],
            threshold_pct=thr,
            exclude_flagged=bool(self.exclude_chk.value),
        )
        if thr != self.opts.threshold_pct and self._catalog is not None:
            try:
                self._catalog.set_kk_threshold_pct(thr)
            except Exception:
                logger.exception("Could not save the KK threshold")
        if new == self.opts:
            return
        self.opts = new
        self._on_change()

    def set_evidence(self, rows: list[tuple[str, str]]) -> None:
        """Show the Auto C0 evidence of the spectra currently shown."""
        if not rows:
            self.evidence.object = ""
            return
        body = "".join(f"<div><b>{html.escape(lbl)}</b>: {html.escape(txt)}</div>" for lbl, txt in rows[:8])
        more = f"<div>… {len(rows) - 8} more</div>" if len(rows) > 8 else ""
        self.evidence.object = f"<div style='font-weight:600; margin-top:2px;'>Series C0 decision</div>{body}{more}"
