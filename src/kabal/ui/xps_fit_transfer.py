"""XPS "Apply this fit model to ticked samples" (2026-11-21, third round): one box used by the Experiment view (step ③) and by Compare.

The source is one sample's region (the one shown in the Experiment view; in Compare a sample chosen among the ticked ones and the
Compare region). **Preview…** lists each other ticked sample: the region the model goes to, whether it replaces components there, or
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

logger = logging.getLogger(__name__)

HEAD = "<div style='font-size:13px; font-weight:700; color:#1f3a5f; margin-top:12px;'>{}</div>"
HELP = "<div style='font-size:12px; line-height:1.35; color:#5b5e64; margin:0;'>{}</div>"
RED = "<div style='font-size:12px; color:#b91c1c;'>{}</div>"
INTRO = (
    "Copies the components, constraints and chemical-state names of {src} to the same region of the other ticked samples, at the same "
    "pass energy, each centre at the same calibrated energy and kept within ± the window, then refits each one: one consistent model for "
    "the series. The fits go into each sample's active analysis only (never into its ★ primary analysis)."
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
        self.window_input = pn.widgets.FloatInput(
            name="± window (eV)", value=SEED_WINDOW_EV, start=0.05, end=SEED_WINDOW_MAX_EV, step=0.05, width=110, margin=(4, 8, 0, 0),
            visible=window is None, css_classes=[f"{css}-window"],
        )  # fmt: skip
        self.preview_btn = pn.widgets.Button(name="Preview…", button_type="default", margin=(8, 8, 0, 0), css_classes=[f"{css}-preview"])
        self.apply_btn = pn.widgets.Button(name="Apply", button_type="primary", margin=(8, 8, 0, 0), visible=False, css_classes=[f"{css}-apply"])
        self.cancel_btn = pn.widgets.Button(name="Cancel", button_type="light", margin=(8, 0, 0, 0), visible=False, css_classes=[f"{css}-cancel"])
        self.table = pn.pane.HTML("", margin=(6, 0, 0, 0), sizing_mode="stretch_width", css_classes=[f"{css}-table"])
        self.intro = pn.pane.HTML(HELP.format(html.escape(INTRO.format(src=source_text))), margin=(2, 0, 0, 0), sizing_mode="stretch_width")
        self.panel = pn.Column(
            pn.pane.HTML(HEAD.format("Apply this fit model to ticked samples"), margin=0), self.intro, self.window_input,
            pn.FlexBox(self.preview_btn, self.apply_btn, self.cancel_btn, margin=0, flex_wrap="wrap"), self.table,
            margin=0, sizing_mode="stretch_width", css_classes=[css],
        )  # fmt: skip
        self.preview_btn.on_click(lambda _e: self.preview())
        self.apply_btn.on_click(lambda _e: self.apply())
        self.cancel_btn.on_click(lambda _e: self.clear())

    @property
    def window(self) -> float:
        if self._window_fn is not None:
            return float(self._window_fn())
        v = self.window_input.value
        return float(v) if v is not None and 0 < float(v) <= SEED_WINDOW_MAX_EV else SEED_WINDOW_EV

    def clear(self) -> None:
        self._plan, self._plan_ctx = [], None
        self.apply_btn.visible = self.cancel_btn.visible = False
        self.table.object = ""

    def preview(self) -> None:
        try:
            store, src, key, ticked = self._context()
            targets = [t for t in ticked if t != src]
            if not targets:
                raise XpsStoreError("Tick the other XPS samples of the series in the Library first.")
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
            f"{'replaces its components' if r['replaces'] else 'no components yet'}</td></tr>"
            for r in ok
        )
        skipped = [r for r in rows if not r["ok"]]
        src_pe = next((r.pass_energy_eV for r in store.sample_regions(src) if r.key == key), None)
        pe_text = f" at PE {src_pe:g} eV" if src_pe is not None else ""
        self.table.object = (
            f"<div style='font-size:12px; color:#475569;'>{html.escape(line)} model of {html.escape(src_name)}{pe_text} "
            f"(centres within ± {self.window:g} eV) into each sample's <b>active analysis</b> (★ primary analyses are not changed), "
            f"for the {html.escape(line)} copy{pe_text}:</div>"
            + (f"<table style='font-size:12px; border-collapse:collapse;' cellpadding='3'>{body}</table>" if ok else "")
            + (
                "<div class='kabal-xps-fit-transfer-skipped' style='font-size:12px; color:#92400e;'>Skipped: "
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
        self._after()


__all__ = ["FitTransferBox"]
