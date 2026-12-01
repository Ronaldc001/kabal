"""XPS fit templates (round 1122c, part 3; one card since round 1122e): used by the Experiment view (step ③) and by Compare.

Round 1122g: in step ③ the card is one compact row, **[Template ▾] [Preview] [Apply]** (applied to the sample shown only), the
template's contents in a collapsed "Contents" section, and **Save as template…** opening a small popover with the name. The
"Choose samples…" mode left the Experiment view; Compare keeps it, limited to the samples in Compare.

The **Templates** card: the template list (the project's templates of the region's line), the chosen template's contents as a
compact table (state, centre rule, FWHM rule, links), **Apply to** "This sample" (the region shown; step ③ only) or "Choose
samples…" (an in-card checklist of the samples with the line at the template's pass energy, pre-ticked from the Library ticks,
``xps_fit_targets.SampleChecklist``), **Remove non-significant components and refit** (on in every new session), **Preview…** /
**Apply**, and below **Save current fit as template** (step ③ only: it needs the region shown, ``XpsStore.save_fit_template``).

Apply seeds every state of the template in each sample at its library energy + the sample's calibration, with the template's
constraints, and fits; with the option on, the components that are not significant are dropped and the rest refitted until all are
significant (``core.xps.templates.fit_parsimonious``). The result lists, per sample, R², the states kept, the states dropped with the
upper bound of their area ("not detected") and the components at a limit. The fits go into each sample's active analysis; the
Preview names it and marks it ★ when it is also the primary one.
"""

from __future__ import annotations

import html
import logging
import re
from collections.abc import Callable
from typing import Any

import panel as pn

from kabal.core.xps.line_match import same_line
from kabal.storage.xps import XpsStore, XpsStoreError
from kabal.ui.xps_fit_targets import WRAP, SampleChecklist, analysis_cell, short_help
from kabal.ui.xps_fit_widgets import DANGER_CSS, GROUP_LABEL, OUTLINE_CSS, POPOVER, QUIET_CSS

logger = logging.getLogger(__name__)

HEAD = "<div style='font-size:13px; font-weight:700; color:#1f3a5f; margin:0;'>{}</div>"
SUB = "<div style='font-size:12.5px; font-weight:700; color:#1f2937; margin:0;'>{}</div>"
HELP = "<div style='font-size:12px; line-height:1.35; color:#5b5e64; margin:0; " + WRAP + "'>{}</div>"
RED = "<div style='font-size:12px; color:#b91c1c; " + WRAP + "'>{}</div>"
INTRO = "Fit several samples the same way, by chemical-state name."
INTRO_MORE = (
    "A template keeps how a region was fitted, by chemical-state name: the states, the doublet settings, the line shape and the "
    "constraints (centre window, FWHM bounds, lock and links). Applied, it seeds every state at its library energy (plus each "
    "sample's calibration) and fits. With the option below, components that are not significant are removed and the rest refitted; "
    "each removed state is kept as not detected with the upper bound of its area. Pass energies are never mixed. The fits go into "
    "each sample's active analysis (the Preview names it, ★ when it is also the primary one)."
)
PRUNE_LABEL = "Remove non-significant components and refit"
THIS_SAMPLE = "This sample"
CHOOSE = "Choose samples…"
CARD = {"border": "1px solid #d7dde5", "border-radius": "8px", "padding": "10px 12px", "box-sizing": "border-box",
        "background": "#fbfcfd", "max-width": "100%", "overflow": "hidden"}  # fmt: skip

#: ``() -> (store, source entry id or None, source region key or None, line, Library-ticked entry ids)``; raises ``XpsStoreError``
Context = Callable[[], tuple[XpsStore, str | None, str | None, str, list[str]]]


def _fmt(v: float | None, d: int = 4) -> str:
    return "—" if v is None else format(v, f".{d}f")


_COUNT = re.compile(r"\b\d+\s+states?\b", re.IGNORECASE)


def template_label(t: Any) -> str:
    """The template's entry in the list (round 1122g, B d): its name, the state count only when the name does not already say it
    ("O 1s, 3 states" stays as it is; "Lattice + OH" becomes "Lattice + OH · 2 states"), and the pass energy."""
    n = len(t.states)
    label = t.name if _COUNT.search(t.name) else f"{t.name} · {n} state{'s' if n != 1 else ''}"
    return label + (f" · PE {t.pass_energy_eV:g} eV" if t.pass_energy_eV is not None else "")


def template_table_html(t: Any) -> str:
    """The template's contents as a compact table: one row per state with its centre rule, FWHM rule and links."""
    rows = []
    for s in t.states:
        if s.fix_center and s.be_eV is not None and not s.center_link:
            centre = f"locked at {s.be_eV:.2f} eV"
        elif s.center_link:
            centre = "linked"
        else:
            centre = f"library ± {s.window_eV:g} eV" if s.window_eV is not None else "free"
        fwhm = (f"{s.fwhm_min:g}–{s.fwhm_max:g} eV" if s.fwhm_typed and s.fwhm_min is not None and s.fwhm_max is not None
                else "0.5–1.5× main peak, ≤ 2.5 eV")  # fmt: skip
        if s.fix_fwhm:
            fwhm += " · locked"
        links = []
        if s.center_link:
            offset = f"{s.center_offset:+.2f}".replace("-", "−")  # a true minus in the number only, never in the state's name
            links.append(f"→ {s.center_link} {offset} eV")
        if s.fwhm_link:
            links.append("FWHM shared" if s.fwhm_link == "__shared__" else f"FWHM = {s.fwhm_link}")
        if s.area_link:
            links.append(f"area = {s.area_ratio:g} × {s.area_link}")
        other = f" <span style='color:#5b5e64;'>({html.escape(s.line)})</span>" if getattr(s, "line", None) else ""  # round 1122f
        rows.append(
            f"<tr class='kabal-xps-templates-state'><td><b>{html.escape(s.name)}</b>{other}</td><td>{html.escape(centre)}</td>"
            f"<td>{html.escape(fwhm)}</td><td>{html.escape(' · '.join(links) or '—')}</td></tr>"
        )
    head = "".join(f"<th align='left' style='font-weight:600; color:#5b5e64;'>{h}</th>" for h in ("State", "Centre", "FWHM", "Links"))
    bits = [html.escape(t.line)]
    if t.doublet:
        bits.append(f"doublet Δ {t.doublet['splitting_eV']:g} eV")
    for ln, d in (getattr(t, "doublets", None) or {}).items():  # round 1122f: the other lines of a mixed region
        bits.append(f"{html.escape(ln)} doublet Δ {d['splitting_eV']:.2f} eV")
    if t.pass_energy_eV is not None:
        bits.append(f"PE {t.pass_energy_eV:g} eV")
    bits.append(f"from {html.escape(t.source)}")
    return (
        f"<div style='font-size:12px; color:#475569; {WRAP}'>{' · '.join(bits)}</div>"
        "<div style='max-width:100%; overflow-x:auto;'><table class='kabal-xps-templates-contents' style='font-size:12px; "
        f"border-collapse:collapse; width:100%; table-layout:auto;' cellpadding='3'><tr>{head}</tr>{''.join(rows)}</table></div>"
    )


class FitTemplateBox:
    """The Templates card. ``can_save`` (step ③) adds "This sample" and "Save current fit as template"; Compare has neither (no
    single sample shown) and always chooses samples. ``after`` runs once the fits are stored."""

    def __init__(self, context: Context, after: Callable[[], None] = lambda: None, can_save: bool = True,
                 css: str = "kabal-xps-templates") -> None:  # fmt: skip
        self._context = context
        self._after = after
        self._can_save = can_save
        self._css = css
        self._plan: list[dict[str, Any]] = []
        self._plan_name: str | None = None
        self.select = pn.widgets.Select(name="Template", options=[], width=320, margin=(4, 8, 0, 0), css_classes=[f"{css}-select"])
        self.summary = pn.pane.HTML("", margin=(4, 0, 0, 0), sizing_mode="stretch_width", css_classes=[f"{css}-summary"])
        self.target = pn.widgets.RadioBoxGroup(
            name="Apply to", options=[THIS_SAMPLE, CHOOSE] if can_save else [CHOOSE], value=THIS_SAMPLE if can_save else CHOOSE,
            inline=True, margin=(2, 0, 0, 0), css_classes=[f"{css}-target"], visible=can_save,
        )  # fmt: skip
        self.checklist = SampleChecklist(f"{css}-samples")
        self.checklist.panel.visible = not can_save
        self.prune = pn.widgets.Checkbox(name=PRUNE_LABEL, value=True, margin=(8, 0, 0, 0), css_classes=[f"{css}-prune"])
        self.preview_btn = pn.widgets.Button(name="Preview…", button_type="default", margin=(8, 8, 0, 0), css_classes=[f"{css}-preview"])
        self.apply_btn = pn.widgets.Button(name="Apply", button_type="primary", margin=(8, 8, 0, 0), visible=False,
                                           css_classes=[f"{css}-apply"])  # fmt: skip
        self.cancel_btn = pn.widgets.Button(name="Cancel", button_type="light", margin=(8, 0, 0, 0), visible=False,
                                            css_classes=[f"{css}-cancel"])  # fmt: skip
        self.table = pn.pane.HTML("", margin=(6, 0, 0, 0), sizing_mode="stretch_width", css_classes=[f"{css}-table"])
        self.name_input = pn.widgets.TextInput(name="Template name", placeholder="e.g. P 2p, 4 states", width=220, margin=(4, 8, 0, 0),
                                               css_classes=[f"{css}-name"], visible=can_save)  # fmt: skip
        self.save_btn = pn.widgets.Button(name="Save", button_type="default", margin=(22, 8, 0, 0),
                                          css_classes=[f"{css}-save"], visible=can_save)  # fmt: skip
        self.message = pn.pane.HTML("", margin=(4, 0, 0, 0), sizing_mode="stretch_width", css_classes=[f"{css}-message"])
        self._build_manage(css)
        if can_save:
            self._build_compact(css)
            return
        save_box = pn.Column(
            pn.pane.HTML(SUB.format("Save current fit as template"), margin=(12, 0, 0, 0), sizing_mode="stretch_width"),
            pn.Row(self.name_input, self.save_btn, margin=0, styles={"flex-wrap": "wrap", "align-items": "flex-end"}), self.message,
            margin=0, sizing_mode="stretch_width", visible=can_save, css_classes=[f"{css}-save-box"],
        )  # fmt: skip
        self.panel = pn.Column(
            pn.pane.HTML(HEAD.format("Templates"), margin=0, sizing_mode="stretch_width"),
            pn.pane.HTML(short_help(INTRO, INTRO_MORE), margin=(2, 0, 0, 0), sizing_mode="stretch_width", css_classes=[f"{css}-intro"]),
            pn.Row(self.select, self.rename_btn, self.delete_btn, margin=0, styles={"align-items": "flex-end"}), self.manage, self.manage_message, self.summary,
            pn.pane.HTML(SUB.format("Apply to"), margin=(8, 0, 0, 0), sizing_mode="stretch_width", visible=can_save),
            self.target, self.checklist.panel, self.prune,
            pn.FlexBox(self.preview_btn, self.apply_btn, self.cancel_btn, margin=0, flex_wrap="wrap"), self.table,
            save_box,
            margin=(12, 0, 0, 0), sizing_mode="stretch_width", css_classes=[css, "kabal-xps-card-box"], styles=CARD,
        )  # fmt: skip
        self._wire()

    def _build_manage(self, css: str) -> None:
        """Round 1124: Rename and Delete (confirmed) of the template chosen. Both only edit the project's template list: fits already
        made keep their own model."""
        quiet = {"margin": 0, "stylesheets": [QUIET_CSS]}
        self.rename_btn = pn.widgets.Button(name="Rename", css_classes=[f"{css}-rename"], description="Give the chosen template another name", **quiet)
        self.delete_btn = pn.widgets.Button(name="Delete", css_classes=[f"{css}-delete"], description="Delete the chosen template "
                                            "(fits already made are not changed)", **quiet)  # fmt: skip
        self.rename_input = pn.widgets.TextInput(name="New name", width=240, margin=(0, 8, 0, 0), css_classes=[f"{css}-rename-input"],
                                                 stylesheets=[".bk-input-group > label { display: none !important; }"])  # fmt: skip
        self.rename_ok = pn.widgets.Button(name="Rename", margin=(0, 8, 0, 0), stylesheets=[OUTLINE_CSS], css_classes=[f"{css}-rename-ok"])
        self.delete_ok = pn.widgets.Button(name="Delete template", margin=(0, 8, 0, 0), stylesheets=[DANGER_CSS], css_classes=[f"{css}-delete-ok"])
        self.manage_cancel = pn.widgets.Button(name="Cancel", margin=0, stylesheets=[QUIET_CSS], css_classes=[f"{css}-manage-cancel"])
        self.manage_text = pn.pane.HTML("", margin=(0, 0, 4, 0), sizing_mode="stretch_width")
        self.manage_message = pn.pane.HTML("", margin=(4, 0, 0, 0), sizing_mode="stretch_width", css_classes=[f"{css}-manage-message"])
        self.manage = pn.Column(
            self.manage_text, pn.Row(self.rename_input, self.rename_ok, self.delete_ok, self.manage_cancel, margin=0,
                                     styles={"align-items": "center", "flex-wrap": "wrap"}),
            visible=False, margin=(8, 0, 0, 0), sizing_mode="stretch_width", css_classes=[f"{css}-manage"], styles={**POPOVER, "max-width": "520px"},
        )  # fmt: skip
        self.rename_btn.on_click(lambda _e: self._open_manage("rename"))
        self.delete_btn.on_click(lambda _e: self._open_manage("delete"))
        self.rename_ok.on_click(lambda _e: self.rename())
        self.delete_ok.on_click(lambda _e: self.delete())
        self.manage_cancel.on_click(lambda _e: setattr(self.manage, "visible", False))

    def _open_manage(self, mode: str) -> None:
        name = self.select.value
        if not name:
            self.manage_message.object = RED.format("Choose a template first.")
            return
        self.rename_input.visible = self.rename_ok.visible = mode == "rename"
        self.delete_ok.visible = mode == "delete"
        if mode == "rename":
            self.rename_input.value = name
            self.manage_text.object = GROUP_LABEL.format(f"Rename “{html.escape(name)}”")
        else:
            self.manage_text.object = (
                f"<div style='font-size:12.5px; color:#7c4a03;'>Delete the template “{html.escape(name)}”? Fits already made are not "
                "changed.</div>"
            )  # fmt: skip
        self.manage.visible = True

    def rename(self) -> None:
        try:
            store = self._context()[0]
            t = store.rename_fit_template(self.select.value, self.rename_input.value or "")
        except XpsStoreError as exc:
            self.manage_text.object = RED.format(html.escape(str(exc)))
            return
        self.manage.visible = False
        self.manage_message.object = f"<div style='font-size:12px; color:#15803d;'>✓ Renamed to “{html.escape(t.name)}”.</div>"
        self.refresh()
        self.select.value = t.name

    def delete(self) -> None:
        try:
            name = self.select.value
            self._context()[0].delete_fit_template(name)
        except XpsStoreError as exc:
            self.manage_text.object = RED.format(html.escape(str(exc)))
            return
        self.manage.visible = False
        self.manage_message.object = (f"<div style='font-size:12px; color:#15803d;'>✓ Deleted the template “{html.escape(name)}”. "
                               "Fits already made are unchanged.</div>")  # fmt: skip
        self.refresh()

    def _wire(self) -> None:
        self.save_btn.on_click(lambda _e: self.save())
        self.preview_btn.on_click(lambda _e: self.preview())
        self.apply_btn.on_click(lambda _e: self.apply())
        self.cancel_btn.on_click(lambda _e: self.clear())
        self.select.param.watch(lambda _e: self._on_select(), "value")
        self.prune.param.watch(lambda _e: self.clear(), "value")
        self.target.param.watch(lambda _e: self._on_target(), "value")
        self.checklist.checks.param.watch(lambda _e: self.clear(), "value")

    def _build_compact(self, css: str) -> None:
        """Step ③ (round 1122g): [Template ▾] [Preview] [Apply] · Save as template… on one row; Contents collapsed below."""
        self.select.margin = 0
        self.select.width = 280
        self.select.stylesheets = [".bk-input-group > label { display: none !important; }"]
        self.preview_btn.name, self.preview_btn.margin, self.preview_btn.stylesheets = "Preview", 0, [OUTLINE_CSS]
        self.apply_btn.name, self.apply_btn.margin, self.apply_btn.stylesheets = "Apply", 0, [OUTLINE_CSS]
        self.apply_btn.button_type, self.apply_btn.visible = "default", True
        self.apply_btn.description = "Apply the template to this sample's region and fit it"
        self.cancel_btn.visible = False
        self.save_open = pn.widgets.Toggle(name="Save as template…", value=False, margin=0, stylesheets=[QUIET_CSS],
                                           css_classes=[f"{css}-save-open"])  # fmt: skip
        self.contents_btn = pn.widgets.Toggle(name="Contents ▸", value=False, margin=0, stylesheets=[QUIET_CSS],
                                              css_classes=[f"{css}-contents-toggle"])  # fmt: skip
        self.contents = pn.Column(self.summary, self.prune, margin=(8, 0, 0, 0), sizing_mode="stretch_width", visible=False,
                                  css_classes=[f"{css}-contents"])  # fmt: skip
        self.name_input.margin = (0, 8, 0, 0)
        self.save_btn.margin = 0
        self.save_btn.stylesheets = [OUTLINE_CSS]
        self.save_cancel = pn.widgets.Button(name="Cancel", margin=(0, 0, 0, 8), stylesheets=[QUIET_CSS])
        self.save_popover = pn.Column(
            pn.pane.HTML(GROUP_LABEL.format("Save the current fit as a template"), margin=(0, 0, 4, 0)),
            pn.Row(self.name_input, self.save_btn, self.save_cancel, margin=0, styles={"align-items": "flex-end", "flex-wrap": "wrap"}),
            visible=False, margin=(8, 0, 0, 0), css_classes=[f"{css}-save-box"], styles={**POPOVER, "max-width": "520px"},
        )  # fmt: skip
        self.panel = pn.Column(
            pn.Row(pn.pane.HTML(HEAD.format("Templates"), margin=0),
                   pn.pane.HTML(short_help("", INTRO_MORE), margin=(0, 0, 0, 0)), margin=0, styles={"align-items": "center"}),
            pn.FlexBox(self.select, self.rename_btn, self.delete_btn, self.preview_btn, self.apply_btn, self.contents_btn, pn.layout.HSpacer(),
                       self.save_open, margin=(8, 0, 0, 0), flex_wrap="wrap", align_items="center", sizing_mode="stretch_width", gap="8px"),
            self.manage, self.manage_message, self.contents, self.save_popover, self.message, self.table,
            margin=(16, 0, 0, 0), sizing_mode="stretch_width", css_classes=[self._css, "kabal-xps-card-box"], styles=CARD,
        )  # fmt: skip
        self.contents_btn.param.watch(lambda e: self._toggle_contents(bool(e.new)), "value")
        self.save_open.param.watch(lambda e: setattr(self.save_popover, "visible", bool(e.new)), "value")
        self.save_cancel.on_click(lambda _e: setattr(self.save_open, "value", False))
        self._wire()

    def _toggle_contents(self, show: bool) -> None:
        self.contents.visible = show
        self.contents_btn.name = "Contents ▾" if show else "Contents ▸"

    # ------------------------------------------------------------------------------------------------------------ list

    @property
    def choosing(self) -> bool:
        return self.target.value == CHOOSE

    def refresh(self) -> None:
        """The templates of the context's line (a line matched as the library is: ``P 2p`` = ``P2p``); the choice is kept."""
        try:
            store, _src, _key, line, _ticked = self._context()
            rows = [t for t in store.list_fit_templates() if same_line(t.line, line)] if line else []
        except XpsStoreError:
            rows, line = [], ""
        labels = {template_label(t): t.name for t in rows}
        cur = self.select.value
        self.select.options = labels
        self.select.value = cur if cur in labels.values() else (next(iter(labels.values())) if labels else None)
        if line and not self.name_input.value:
            self.name_input.placeholder = f"e.g. {line}, 4 states"
        self._on_select()

    def _on_target(self) -> None:
        self.checklist.panel.visible = self.choosing
        self.clear()
        if self.choosing:
            self.fill_checklist()

    def fill_checklist(self) -> None:
        """Every sample with the template's line at its pass energy (the others greyed, with the reason), pre-ticked from the
        Library ticks the first time for this template and region."""
        name = self.select.value
        try:
            store, src, key, line, ticked = self._context()
            if not name:
                self.checklist.set_rows([], [], None)
                return
            t = store.fit_template(name)
            rows = store.fit_targets(t.line or line, t.pass_energy_eV)
        except XpsStoreError as exc:
            self.checklist.set_rows([], [], None)
            self.checklist.greyed.object = RED.format(html.escape(str(exc)))
            return
        if not self._can_save:  # round 1122g: Compare's card is limited to the samples in Compare
            inside = set(ticked)
            rows = [r for r in rows if r.get("entry_id") in inside]
        self.checklist.set_rows(rows, list(ticked), (name, src, key))

    def _on_select(self) -> None:
        self.clear()
        name = self.select.value
        if not name:
            self.summary.object = HELP.format("No template for this line yet: fit a region, name its components with chemical states, "
                                              "then save it below.")  # fmt: skip
            if self.choosing:
                self.checklist.set_rows([], [], None)
            return
        try:
            t = self._context()[0].fit_template(name)
        except XpsStoreError as exc:
            self.summary.object = RED.format(html.escape(str(exc)))
            return
        self.summary.object = template_table_html(t)
        if self.choosing:
            self.fill_checklist()

    # ------------------------------------------------------------------------------------------------------------ actions

    def clear(self) -> None:
        self._plan, self._plan_name = [], None
        self.apply_btn.visible = self._can_save  # step ③: Apply is always there (it applies to this sample)
        self.cancel_btn.visible = False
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
        if self._can_save:
            self.save_open.value = False  # round 1122g: the popover closes once saved
        self.refresh()
        self.select.value = t.name

    def targets(self) -> list[str]:
        """The samples the template goes to: the sample shown ("This sample") or the ticks of the in-card checklist."""
        if not self.choosing:
            src = self._context()[1]
            if src is None:
                raise XpsStoreError("No sample shown.")
            return [src]
        ctx = self._context()
        if self.checklist._source != (self.select.value, ctx[1], ctx[2]):
            self.fill_checklist()  # not filled yet for this template and region
        if not self.checklist.value:
            raise XpsStoreError("Tick at least one sample in the list (Select all ticks every sample that has this region).")
        return self.checklist.value

    def preview(self) -> None:
        name = self.select.value
        try:
            if not name:
                raise XpsStoreError("Choose a template first (or save one).")
            store = self._context()[0]
            rows = store.plan_template(name, self.targets())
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
            f"<td>{analysis_cell(r)}</td></tr>"
            for r in ok
        )
        pe = f" at PE {t.pass_energy_eV:g} eV" if t.pass_energy_eV is not None else ""
        self.table.object = (
            f"<div style='font-size:12px; color:#475569; {WRAP}'>“{html.escape(t.name)}” into each sample's active analysis, "
            f"for the {html.escape(t.line)} copy{pe}"
            f"{'; non-significant components removed and refitted' if self.prune.value else ''}:</div>"
            + (f"<div style='max-width:100%; overflow-x:auto;'><table style='font-size:12px; border-collapse:collapse;' cellpadding='3'>"
               f"{body}</table></div>" if ok else "")
            + (f"<div class='kabal-xps-templates-skipped' style='font-size:12px; color:#92400e; {WRAP}'>Skipped: "
               + html.escape("; ".join(f"{r['name']} ({r['reason']})" for r in skipped)) + "</div>" if skipped else "")
            + ("" if ok else "<div style='font-size:12px; color:#92400e;'>Nothing to apply.</div>")
        )  # fmt: skip
        if self._can_save:
            self.apply_btn.visible = True
        else:
            self.apply_btn.name = f"Apply to {len(ok)} sample{'s' if len(ok) != 1 else ''}"
            self.apply_btn.visible = bool(ok)
            self.cancel_btn.visible = True

    def apply(self) -> None:
        if self._can_save and (not self._plan or self._plan_name is None):  # round 1122g: Apply needs no Preview in step ③
            try:
                if not self.select.value:
                    raise XpsStoreError("Choose a template first (or save one).")
                self._plan = self._context()[0].plan_template(self.select.value, self.targets())
                self._plan_name = self.select.value
            except XpsStoreError as exc:
                self.clear()
                self.table.object = RED.format(html.escape(str(exc)))
                return
            if not any(r["ok"] for r in self._plan):
                reason = "; ".join(str(r.get("reason") or "") for r in self._plan if not r["ok"])
                self.clear()
                self.table.object = RED.format(html.escape(f"Not applied: {reason or 'nothing to apply'}."))
                return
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
        result = self.result_html(name, rows)
        self._after()  # step ③ redraws at once (round 1122f); the redraw refreshes this card, so the result is written after it
        self.table.object = result

    @staticmethod
    def result_html(name: str, rows: list[dict[str, Any]]) -> str:
        done = [r for r in rows if r.get("fitted")]
        failed = [r for r in rows if r.get("ok") and not r.get("fitted")]

        def dropped(r: dict[str, Any]) -> str:
            return "; ".join(f"{d['name']} n.d. (area ≤ {d['bound']:.0f})" for d in r["dropped"]) or "—"

        def limits(r: dict[str, Any]) -> str:
            return "; ".join(f"{k}: {', '.join(v)}" for k, v in r["at_limit"].items())

        def left(r: dict[str, Any]) -> str:  # round 1122g (B f): every state not seeded (or seeded without its link), with why
            return "; ".join(f"{d['state']}: {d['reason']}" for d in r.get("left_out") or []) or "—"

        lines = "".join(
            f"<tr class='kabal-xps-templates-done-row'><td>{html.escape(r['name'])}</td><td style='font-family:monospace;'>"
            f"{_fmt(r['r2'])}</td><td>{html.escape(', '.join(r['kept']))}</td>"
            f"<td style='color:#475569;'>{html.escape(dropped(r))}</td>"
            f"<td class='kabal-xps-templates-left-out' style='color:#92400e;'>{html.escape(left(r))}</td>"
            f"<td style='color:#b45309;'>{html.escape(limits(r))}</td></tr>"
            for r in done
        )
        head = ("<tr style='color:#5b5e64;'><th align='left'>Sample</th><th align='left'>R²</th><th align='left'>Kept</th>"
                "<th align='left'>Not detected (upper bound)</th><th align='left'>Not seeded (why)</th>"
                "<th align='left'>At a limit</th></tr>")  # fmt: skip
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
