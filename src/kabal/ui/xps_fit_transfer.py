"""XPS "Apply this fit model" (2026-11-21, third round): one box used by the Experiment view (step ③) and by Compare.

The source is one sample's region (the one shown in the Experiment view; in Compare a sample chosen among the ticked ones and the
Compare region). The targets are chosen in the box (round 1122e, ``xps_fit_targets.SampleChecklist``): every other sample with the
line at the source's pass energy, pre-ticked from the Library ticks, with Select all / none; the others greyed with the reason.
The fits go into each target's active analysis; the Preview marks a target whose active analysis is also its ★ primary one.
**Preview…** lists each chosen sample: the region the model goes to, whether it replaces components there, or
why it is skipped (no such region, no background). **Apply** copies the components, constraints and names to every target (same
calibrated centres, each free centre within ± the window) and refits each one (``XpsStore.apply_fit_model``); the result lists R² and
the components that ended up not significant (flagged, kept).
"""

from __future__ import annotations

import html
import logging
from collections.abc import Callable
from typing import Any

import panel as pn

from kabal.core.xps.state_seed import SEED_WINDOW_EV, SEED_WINDOW_MAX_EV
from kabal.storage.xps import XpsStore, XpsStoreError
from kabal.ui.xps_fit_targets import WRAP, SampleChecklist, analysis_cell, short_help

logger = logging.getLogger(__name__)

HEAD = "<div style='font-size:13px; font-weight:700; color:#1f3a5f; margin-top:12px;'>{}</div>"
RED = "<div style='font-size:12px; color:#b91c1c; " + WRAP + "'>{}</div>"
INTRO = "Copy the components of {src} to the samples ticked below and refit each one."
INTRO_MORE = (
    "Copies the components, constraints and chemical-state names of {src} to the same region of each chosen sample, at the same pass "
    "energy, each centre at the same calibrated energy and kept within ± the window, then refits each one: one consistent model for "
    "the series. The fits go into each target's active analysis; the Preview marks a target whose active analysis is also its ★ "
    "primary one (that primary analysis is then changed)."
)

#: ``() -> (store, source entry id, region key, ticked entry ids)``; raises ``XpsStoreError`` with what is missing
Context = Callable[[], tuple[XpsStore, str, str, list[str]]]


class FitTransferBox:
    """The box: window, Preview… / Apply / Cancel, and the table. ``window`` (optional) reads the ± window from another control (the
    Experiment view shares step ③'s); otherwise the box shows its own field. ``after`` runs once the fits are stored."""

    def __init__(self, context: Context, after: Callable[[], None] = lambda: None, window: Callable[[], float] | None = None,
                 source_text: str = "the region shown", css: str = "kabal-xps-fit-transfer") -> None:  # fmt: skip
        self._context = context
        self._after = after
        self._window_fn = window
        self._plan: list[dict[str, Any]] = []
        self._plan_ctx: tuple[str, str] | None = None
        self.checklist = SampleChecklist(f"{css}-samples")
        self.window_input = pn.widgets.FloatInput(
            name="± window (eV)", value=SEED_WINDOW_EV, start=0.05, end=SEED_WINDOW_MAX_EV, step=0.05, width=110, margin=(4, 8, 0, 0),
            visible=window is None, css_classes=[f"{css}-window"],
        )  # fmt: skip
        self.preview_btn = pn.widgets.Button(name="Preview…", button_type="default", margin=(8, 8, 0, 0), css_classes=[f"{css}-preview"])
        self.apply_btn = pn.widgets.Button(name="Apply", button_type="primary", margin=(8, 8, 0, 0), visible=False, css_classes=[f"{css}-apply"])
        self.cancel_btn = pn.widgets.Button(name="Cancel", button_type="light", margin=(8, 0, 0, 0), visible=False, css_classes=[f"{css}-cancel"])
        self.table = pn.pane.HTML("", margin=(6, 0, 0, 0), sizing_mode="stretch_width", css_classes=[f"{css}-table"])
        self.intro = pn.pane.HTML(short_help(INTRO.format(src=source_text), INTRO_MORE.format(src=source_text)), margin=(2, 0, 0, 0),
                                  sizing_mode="stretch_width", css_classes=[f"{css}-intro"])  # fmt: skip
        self.panel = pn.Column(
            pn.pane.HTML(HEAD.format("Apply this fit model"), margin=0, sizing_mode="stretch_width"), self.intro, self.window_input,
            pn.pane.HTML("<div style='font-size:12.5px; font-weight:700; color:#1f2937;'>Apply to: choose samples</div>", margin=(6, 0, 0, 0),
                         sizing_mode="stretch_width"),
            self.checklist.panel,
            pn.FlexBox(self.preview_btn, self.apply_btn, self.cancel_btn, margin=0, flex_wrap="wrap"), self.table,
            margin=(12, 0, 0, 0), sizing_mode="stretch_width", css_classes=[css, "kabal-xps-card-box"],
            styles={"border": "1px solid #d7dde5", "border-radius": "8px", "padding": "10px 12px", "box-sizing": "border-box",
                    "background": "#fbfcfd", "max-width": "100%", "overflow": "hidden"},
        )  # fmt: skip
        self.checklist.checks.param.watch(lambda _e: self.clear(), "value")
        self.preview_btn.on_click(lambda _e: self.preview())
        self.apply_btn.on_click(lambda _e: self.apply())
        self.cancel_btn.on_click(lambda _e: self.clear())

    @property
    def window(self) -> float:
        if self._window_fn is not None:
            return float(self._window_fn())
        v = self.window_input.value
        return float(v) if v is not None and 0 < float(v) <= SEED_WINDOW_MAX_EV else SEED_WINDOW_EV

    def refresh(self) -> None:
        """Every other sample with the source's line at the source's pass energy (the others greyed, with the reason), pre-ticked
        from the Library ticks the first time for this source region."""
        try:
            store, src, key, ticked = self._context()
            line = store.region_line(src, key)
            pe = next((r.pass_energy_eV for r in store.sample_regions(src) if r.key == key), None)
            rows = store.fit_targets(line, pe, exclude=src)
        except XpsStoreError as exc:
            self.checklist.set_rows([], [], None)
            self.checklist.greyed.object = RED.format(html.escape(str(exc)))
            return
        self.checklist.set_rows(rows, list(ticked), (src, key))

    def clear(self) -> None:
        self._plan, self._plan_ctx = [], None
        self.apply_btn.visible = self.cancel_btn.visible = False
        self.table.object = ""

    def preview(self) -> None:
        try:
            store, src, key, _ticked = self._context()
            if self.checklist._source != (src, key):
                self.refresh()  # not filled yet for this source region
            targets = [t for t in self.checklist.value if t != src]
            if not targets:
                raise XpsStoreError("Tick at least one sample in the list above (Select all ticks every sample that has this region).")
            rows = store.plan_fit_transfer(src, key, targets)
            line = store.region_line(src, key)
            src_name = store.require_entry(src).name
        except XpsStoreError as exc:
            self.clear()
            self.table.object = RED.format(html.escape(str(exc)))
            return
        except Exception as exc:  # never break the view for the preview; logged and said
            logger.exception("Apply fit model: preview failed")
            self.clear()
            self.table.object = RED.format(f"Could not prepare the copy: {html.escape(str(exc))}")
            return
        self._plan, self._plan_ctx = rows, (src, key)
        ok = [r for r in rows if r["ok"]]
        body = "".join(
            f"<tr class='kabal-xps-fit-transfer-row'><td>{html.escape(r['name'])}</td><td style='color:#5b5e64;'>"
            f"{'replaces its components' if r['replaces'] else 'no components yet'}</td><td>{analysis_cell(r)}</td></tr>"
            for r in ok
        )
        skipped = [r for r in rows if not r["ok"]]
        src_pe = next((r.pass_energy_eV for r in store.sample_regions(src) if r.key == key), None)
        pe_text = f" at PE {src_pe:g} eV" if src_pe is not None else ""
        self.table.object = (
            f"<div style='font-size:12px; color:#475569; {WRAP}'>{html.escape(line)} model of {html.escape(src_name)}{pe_text} "
            f"(centres within ± {self.window:g} eV) into each target's active analysis, for the {html.escape(line)} copy{pe_text} "
            "(★ primary = that sample's active analysis is its primary one, which is then changed):</div>"
            + (f"<div style='max-width:100%; overflow-x:auto;'><table style='font-size:12px; border-collapse:collapse;' cellpadding='3'>"
               f"{body}</table></div>" if ok else "")
            + (
                f"<div class='kabal-xps-fit-transfer-skipped' style='font-size:12px; color:#92400e; {WRAP}'>Skipped: "
                + html.escape("; ".join(f"{r['name']} ({r['reason']})" for r in skipped)) + "</div>"
                if skipped else ""
            )
            + ("" if ok else "<div style='font-size:12px; color:#92400e;'>Nothing to apply.</div>")
        )  # fmt: skip
        self.apply_btn.name = f"Apply to {len(ok)} sample{'s' if len(ok) != 1 else ''}"
        self.apply_btn.visible = bool(ok)
        self.cancel_btn.visible = True

    def apply(self) -> None:
        if not self._plan or self._plan_ctx is None:
            return
        src, key = self._plan_ctx
        targets = [r["entry_id"] for r in self._plan if r["ok"]]
        try:
            store = self._context()[0]
            rows = store.apply_fit_model(src, key, targets, self.window)
        except Exception as exc:  # logged and said
            logger.exception("Apply fit model: apply failed")
            self.clear()
            self.table.object = RED.format(f"Could not apply the model: {html.escape(str(exc))}")
            return
        self.clear()
        self._after()  # step ③ redraws at once (round 1122f); the result is written after the redraw
        done = [r for r in rows if r["fitted"]]
        failed = [r for r in rows if r["ok"] and not r["fitted"]]
        lines = "".join(
            f"<tr class='kabal-xps-fit-transfer-done-row'><td>{html.escape(r['name'])}</td><td style='font-family:monospace;'>R² "
            f"{'—' if r['r2'] is None else format(r['r2'], '.4f')}</td><td style='color:#92400e;'>"
            f"{html.escape('not significant: ' + ', '.join(r['not_significant'])) if r['not_significant'] else ''}</td></tr>"
            for r in done
        )
        self.table.object = (
            f"<div class='kabal-xps-fit-transfer-done' style='font-size:12px; color:#15803d;'>✓ Model applied and refitted in "
            f"{len(done)} sample{'s' if len(done) != 1 else ''}.</div>"
            + (f"<table style='font-size:12px; border-collapse:collapse;' cellpadding='3'>{lines}</table>" if done else "")
            + (
                "<div style='font-size:12px; color:#92400e;'>Not fitted: "
                + html.escape("; ".join(f"{r['name']} ({r['reason']})" for r in failed)) + "</div>"
                if failed else ""
            )
            + ("<div style='font-size:12px; color:#5b5e64;'>Not significant components are flagged and kept.</div>"
               if any(r["not_significant"] for r in done) else "")
        )  # fmt: skip


__all__ = ["FitTransferBox"]
