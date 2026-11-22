"""XPS fit templates (round 1122c, part 3): one box used by the Experiment view (step ③) and by Compare.

**Save as template** (step ③ only: it needs the region shown) stores the region's model by chemical-state name
(``XpsStore.save_fit_template``). The list shows the project's templates of the region's line. **Apply template to ticked samples**:
**Preview…** lists each ticked sample (the copy of the line at the template's pass energy, whether it replaces components there, or
why it is skipped), **Apply** seeds every state of the template in each sample at its library energy + the sample's calibration, with
the template's constraints, and fits; with **Remove non-significant components and refit** (on by default) the components that are
not significant are dropped and the rest refitted until all are significant (``core.xps.templates.fit_parsimonious``). The result
lists, per sample, R², the states kept, the states dropped with the upper bound of their area ("not detected") and the components at
a limit. The fits go into each sample's active analysis only.
"""

from __future__ import annotations

import html
import logging
from collections.abc import Callable
from typing import Any

import panel as pn

from kabal.core.xps.line_match import same_line
from kabal.storage.xps import XpsStore, XpsStoreError

logger = logging.getLogger(__name__)

HEAD = "<div style='font-size:13px; font-weight:700; color:#1f3a5f; margin-top:12px;'>{}</div>"
HELP = "<div style='font-size:12px; line-height:1.35; color:#5b5e64; margin:0;'>{}</div>"
RED = "<div style='font-size:12px; color:#b91c1c;'>{}</div>"
INTRO = (
    "A fit template keeps how a region was fitted, by chemical-state name: the states, the doublet settings, the line shape and the "
    "constraints (centre window, FWHM bounds, lock and links). Applied to the ticked samples, it seeds every state at its library "
    "energy (plus each sample's calibration) and fits; with the option below, components that are not significant are removed and the "
    "rest refitted, and each removed state is kept as not detected with the upper bound of its area. Pass energies are never mixed; "
    "the fits go into each sample's active analysis only."
)
PRUNE_LABEL = "Remove non-significant components and refit"

#: ``() -> (store, source entry id or None, source region key or None, line, ticked entry ids)``; raises ``XpsStoreError``
Context = Callable[[], tuple[XpsStore, str | None, str | None, str, list[str]]]


def _fmt(v: float | None, d: int = 4) -> str:
    return "—" if v is None else format(v, f".{d}f")


class FitTemplateBox:
    """The box: Save as template (when the context gives a source region), the template list, the parsimony option, Preview… /
    Apply / Cancel and the result table. ``after`` runs once the fits are stored."""

    def __init__(self, context: Context, after: Callable[[], None] = lambda: None, can_save: bool = True,
                 css: str = "kabal-xps-templates") -> None:  # fmt: skip
        self._context = context
        self._after = after
        self._plan: list[dict[str, Any]] = []
        self._plan_name: str | None = None
        self.name_input = pn.widgets.TextInput(name="Template name", placeholder="e.g. P 2p, 4 states", width=220, margin=(4, 8, 0, 0),
                                               css_classes=[f"{css}-name"], visible=can_save)  # fmt: skip
        self.save_btn = pn.widgets.Button(name="Save as template", button_type="default", margin=(22, 8, 0, 0),
                                          css_classes=[f"{css}-save"], visible=can_save)  # fmt: skip
        self.select = pn.widgets.Select(name="Template", options=[], width=320, margin=(4, 8, 0, 0), css_classes=[f"{css}-select"])
        self.summary = pn.pane.HTML("", margin=(2, 0, 0, 0), sizing_mode="stretch_width", css_classes=[f"{css}-summary"])
        self.prune = pn.widgets.Checkbox(name=PRUNE_LABEL, value=True, margin=(8, 0, 0, 0), css_classes=[f"{css}-prune"])
        self.preview_btn = pn.widgets.Button(name="Preview…", button_type="default", margin=(8, 8, 0, 0), css_classes=[f"{css}-preview"])
        self.apply_btn = pn.widgets.Button(name="Apply", button_type="primary", margin=(8, 8, 0, 0), visible=False,
                                           css_classes=[f"{css}-apply"])  # fmt: skip
        self.cancel_btn = pn.widgets.Button(name="Cancel", button_type="light", margin=(8, 0, 0, 0), visible=False,
                                            css_classes=[f"{css}-cancel"])  # fmt: skip
        self.table = pn.pane.HTML("", margin=(6, 0, 0, 0), sizing_mode="stretch_width", css_classes=[f"{css}-table"])
        self.message = pn.pane.HTML("", margin=(4, 0, 0, 0), sizing_mode="stretch_width", css_classes=[f"{css}-message"])
        self.panel = pn.Column(
            pn.pane.HTML(HEAD.format("Fit templates"), margin=0), pn.pane.HTML(HELP.format(html.escape(INTRO)), margin=(2, 0, 0, 0)),
            pn.Row(self.name_input, self.save_btn, margin=0, styles={"flex-wrap": "wrap", "align-items": "flex-end"}), self.message,
            pn.pane.HTML("<b style='font-size:12.5px;'>Apply template to ticked samples</b>", margin=(8, 0, 0, 0)),
            self.select, self.summary, self.prune,
            pn.FlexBox(self.preview_btn, self.apply_btn, self.cancel_btn, margin=0, flex_wrap="wrap"), self.table,
            margin=0, sizing_mode="stretch_width", css_classes=[css],
        )  # fmt: skip
        self.save_btn.on_click(lambda _e: self.save())
        self.preview_btn.on_click(lambda _e: self.preview())
        self.apply_btn.on_click(lambda _e: self.apply())
        self.cancel_btn.on_click(lambda _e: self.clear())
        self.select.param.watch(lambda _e: self._on_select(), "value")
        self.prune.param.watch(lambda _e: self.clear(), "value")

    # ------------------------------------------------------------------------------------------------------------ list

    def refresh(self) -> None:
        """The templates of the context's line (a line matched as the library is: ``P 2p`` = ``P2p``); the choice is kept."""
        try:
            store, _src, _key, line, _ticked = self._context()
            rows = [t for t in store.list_fit_templates() if same_line(t.line, line)] if line else []
        except XpsStoreError:
            rows, line = [], ""
        labels = {
            f"{t.name} · {len(t.states)} state{'s' if len(t.states) != 1 else ''}"
            + (f" · PE {t.pass_energy_eV:g} eV" if t.pass_energy_eV is not None else ""): t.name
            for t in rows
        }  # fmt: skip
        cur = self.select.value
        self.select.options = labels
        self.select.value = cur if cur in labels.values() else (next(iter(labels.values())) if labels else None)
        if line and not self.name_input.value:
            self.name_input.placeholder = f"e.g. {line}, 4 states"
        self._on_select()

    def _on_select(self) -> None:
        self.clear()
        name = self.select.value
        if not name:
            self.summary.object = HELP.format("No template for this line yet: fit a region, name its components with chemical states, "
                                              "then Save as template.")  # fmt: skip
            return
        try:
            t = self._context()[0].fit_template(name)
        except XpsStoreError as exc:
            self.summary.object = RED.format(html.escape(str(exc)))
            return
        bits = []
        for s in t.states:
            if s.center_link:
                c = [f"centre → {s.center_link} {s.center_offset:+.2f} eV"]
            elif s.fix_center and s.be_eV is not None:
                c = [f"centre locked at {s.be_eV:.2f} eV"]
            else:
                c = [f"± {s.window_eV:g} eV" if s.window_eV is not None else "centre free"]
            c.append(f"FWHM {s.fwhm_min:g}–{s.fwhm_max:g} eV" if s.fwhm_typed and s.fwhm_min is not None and s.fwhm_max is not None
                     else "FWHM 0.5–1.5× the main peak (≤ 2.5 eV)")  # fmt: skip
            if s.fix_fwhm:
                c.append("FWHM locked")
            if s.fwhm_link:
                c.append("shared FWHM" if s.fwhm_link == "__shared__" else f"FWHM = {s.fwhm_link}")
            if s.area_link:
                c.append(f"area → {s.area_link} ×{s.area_ratio:g}")
            bits.append(f"<b>{html.escape(s.name)}</b> ({html.escape(', '.join(c))})")
        dbl = f" · doublet Δ {t.doublet['splitting_eV']:g} eV" if t.doublet else ""
        self.summary.object = HELP.format(f"{html.escape(t.line)}{dbl} · from {html.escape(t.source)}: " + "; ".join(bits))

    # ------------------------------------------------------------------------------------------------------------ actions

    def clear(self) -> None:
        self._plan, self._plan_name = [], None
        self.apply_btn.visible = self.cancel_btn.visible = False
        self.table.object = ""

    def save(self) -> None:
        try:
            store, src, key, line, _ticked = self._context()
            if src is None or key is None:
                raise XpsStoreError("Show the region whose fit you want to save.")
            name = (self.name_input.value or "").strip() or f"{line}, {len(store.fit_model(src, key).components)} states"
            t = store.save_fit_template(src, key, name)
        except XpsStoreError as exc:
            self.message.object = RED.format(html.escape(str(exc)))
            return
        except Exception as exc:  # logged and said
            logger.exception("Fit template: save failed")
            self.message.object = RED.format(f"Could not save the template: {html.escape(str(exc))}")
            return
        self.message.object = (f"<div class='kabal-xps-templates-saved' style='font-size:12px; color:#15803d;'>✓ Saved “{html.escape(t.name)}” "
                               f"({len(t.states)} states: {html.escape(', '.join(t.state_names))}).</div>")  # fmt: skip
        self.name_input.value = ""
        self.refresh()
        self.select.value = t.name

    def preview(self) -> None:
        name = self.select.value
        try:
            if not name:
                raise XpsStoreError("Choose a template first (or save one).")
            store, _src, _key, _line, ticked = self._context()
            if not ticked:
                raise XpsStoreError("Tick the XPS samples of the series in the Library first.")
            rows = store.plan_template(name, ticked)
            t = store.fit_template(name)
        except XpsStoreError as exc:
            self.clear()
            self.table.object = RED.format(html.escape(str(exc)))
            return
        except Exception as exc:  # never break the view for the preview; logged and said
            logger.exception("Fit template: preview failed")
            self.clear()
            self.table.object = RED.format(f"Could not prepare the template: {html.escape(str(exc))}")
            return
        self._plan, self._plan_name = rows, name
        ok = [r for r in rows if r["ok"]]
        skipped = [r for r in rows if not r["ok"]]
        body = "".join(
            f"<tr class='kabal-xps-templates-row'><td>{html.escape(r['name'])}</td><td style='color:#5b5e64;'>"
            f"{'replaces its components' if r['replaces'] else 'no components yet'}</td>"
            f"<td style='color:#5b5e64;'>analysis: {html.escape(r.get('analysis') or '—')}</td></tr>"
            for r in ok
        )
        pe = f" at PE {t.pass_energy_eV:g} eV" if t.pass_energy_eV is not None else ""
        self.table.object = (
            f"<div style='font-size:12px; color:#475569;'>“{html.escape(t.name)}” into each sample's <b>active analysis</b> "
            f"(named per sample below; ★ = it is also the primary one), for the {html.escape(t.line)} copy{pe}"
            f"{'; non-significant components removed and refitted' if self.prune.value else ''}:</div>"
            + (f"<table style='font-size:12px; border-collapse:collapse;' cellpadding='3'>{body}</table>" if ok else "")
            + ("<div class='kabal-xps-templates-skipped' style='font-size:12px; color:#92400e;'>Skipped: "
               + html.escape("; ".join(f"{r['name']} ({r['reason']})" for r in skipped)) + "</div>" if skipped else "")
            + ("" if ok else "<div style='font-size:12px; color:#92400e;'>Nothing to apply.</div>")
        )  # fmt: skip
        self.apply_btn.name = f"Apply to {len(ok)} sample{'s' if len(ok) != 1 else ''}"
        self.apply_btn.visible = bool(ok)
        self.cancel_btn.visible = True

    def apply(self) -> None:
        if not self._plan or self._plan_name is None:
            return
        name = self._plan_name
        targets = [r["entry_id"] for r in self._plan if r["ok"]]
        try:
            rows = self._context()[0].apply_template(name, targets, prune=bool(self.prune.value))
        except Exception as exc:  # logged and said
            logger.exception("Fit template: apply failed")
            self.clear()
            self.table.object = RED.format(f"Could not apply the template: {html.escape(str(exc))}")
            return
        self.clear()
        self.table.object = self.result_html(name, rows)
        self._after()

    @staticmethod
    def result_html(name: str, rows: list[dict[str, Any]]) -> str:
        done = [r for r in rows if r.get("fitted")]
        failed = [r for r in rows if r.get("ok") and not r.get("fitted")]

        def dropped(r: dict[str, Any]) -> str:
            return "; ".join(f"{d['name']} n.d. (area ≤ {d['bound']:.0f})" for d in r["dropped"]) or "—"

        def limits(r: dict[str, Any]) -> str:
            return "; ".join(f"{k}: {', '.join(v)}" for k, v in r["at_limit"].items())

        lines = "".join(
            f"<tr class='kabal-xps-templates-done-row'><td>{html.escape(r['name'])}</td><td style='font-family:monospace;'>"
            f"{_fmt(r['r2'])}</td><td>{html.escape(', '.join(r['kept']))}</td>"
            f"<td style='color:#475569;'>{html.escape(dropped(r))}</td>"
            f"<td style='color:#b45309;'>{html.escape(limits(r))}</td></tr>"
            for r in done
        )
        head = ("<tr style='color:#5b5e64;'><th align='left'>Sample</th><th align='left'>R²</th><th align='left'>Kept</th>"
                "<th align='left'>Not detected (upper bound)</th><th align='left'>At a limit</th></tr>")  # fmt: skip
        notes = [f"{r['name']}: {n}" for r in done for n in r.get("notes") or []]
        return (
            f"<div class='kabal-xps-templates-done' style='font-size:12px; color:#15803d;'>✓ “{html.escape(name)}” applied and fitted "
            f"in {len(done)} sample{'s' if len(done) != 1 else ''}.</div>"
            + (f"<table style='font-size:12px; border-collapse:collapse;' cellpadding='3'>{head}{lines}</table>" if done else "")
            + ("<div style='font-size:12px; color:#92400e;'>Not fitted: "
               + html.escape("; ".join(f"{r['name']} ({r['reason']})" for r in failed)) + "</div>" if failed else "")
            + "".join(f"<div class='kabal-xps-templates-note' style='font-size:12px; color:#92400e;'>{html.escape(n)}.</div>" for n in notes)
        )  # fmt: skip


__all__ = ["PRUNE_LABEL", "FitTemplateBox"]
