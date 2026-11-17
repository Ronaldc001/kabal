"""The depth-profile view of the XPS card (Phase 14e; design section 9, the user's answers 11–13 of 2026-11-15).

A ``.pro`` file joins the surface spectra of the same position (one sample entry, two views). In the Depth profile view the guided
steps ①–④ work on the **template cycle** (selectable, default 0: its background and fitted components are the template). The
calibration of a cycle is the sample's, or the last "from cycle N use reference X" rule at or before it. This view shows the series::

    note: Monatomic Ar+ sputtering: … (sputtered series only)           ion source as the header gives it · SputterMode · cycles
    Cycles of <region>              one curve per cycle, each on its own calibrated axis (one shift per cycle, design section 5)
    Every line over the cycles      [Area ÷ cycle 0 | Area | Atomic %]
    Chemical states over the cycles [Fit every cycle]  shares with ±1σ; the template = the fit of cycle 0 (step ③)
    table: cycle · time (unverified) · calibration of that cycle · fit quality · components not significant

The horizontal axis is "Sputter cycle"; the times decoded from the file are shown with "(unverified)" (answer 12). The monatomic Ar⁺
note is written in every figure of a sputtered series so an exported figure keeps it (answer 11).
"""

from __future__ import annotations

import html
from typing import TYPE_CHECKING, Any

import numpy as np
import panel as pn

from kabal.core.xps.calibration import DEFAULT_C1S_EV, Calibration
from kabal.core.xps.profile import UNVERIFIED
from kabal.storage.xps import XpsStoreError
from kabal.ui.app_style import StyledPlotly
from kabal.ui.style import ACCENT, SEGMENTED_CSS
from kabal.ui.xps_plots import build_profile_region_figure, build_profile_shares_figure, build_profile_trend_figure
from kabal.ui.xrd_plots import message_figure

if TYPE_CHECKING:
    from kabal.ui.xps_section import XpsSection

TREND_RELATIVE = "Area ÷ cycle 0"
TREND_AREA = "Area"
TREND_ATOMIC = "Atomic %"
PLOT_HEIGHT = 360
HELP = "<div style='font-size:12px; line-height:1.4; color:#5b5e64; margin:0;'>{}</div>"
HEADING = "<div style='font-size:14px; font-weight:700; color:#1f3a5f; margin:0;'>{}</div>"
AMBER = "<div style='font-size:12.5px; line-height:1.4; color:#b45309; margin:0;'>{}</div>"
OUTLINE_CSS = (
    ".bk-btn { height: 32px !important; font-weight: 600 !important; color: #1f3a5f !important; border: 1px solid #8a8f98 !important; "
    "background: #ffffff !important; }"
)
LARGE_BUTTON_CSS = f"""
.bk-btn {{ height: 40px !important; min-height: 40px !important; font-size: 15px !important; font-weight: 700 !important;
  padding: 0 22px !important; border-radius: 8px !important; background: {ACCENT} !important; border: 1px solid {ACCENT} !important;
  color: #ffffff !important; }}
.bk-btn:hover:not(:disabled) {{ background: #2a4a75 !important; }}
.bk-btn:disabled {{ opacity: 0.45 !important; }}
"""


def _plot(css: str) -> StyledPlotly:
    return StyledPlotly(
        None, style_group="experiment", style_kind="xps_profile", style_label="XPS depth profile", sizing_mode="stretch_both", margin=0,
        css_classes=[css], config={"responsive": True, "scrollZoom": False, "displayModeBar": "hover", "displaylogo": False},
    )  # fmt: skip


def _box(plot: StyledPlotly) -> pn.Column:
    return pn.Column(plot, sizing_mode="stretch_width", height=PLOT_HEIGHT, margin=(8, 0, 0, 0), styles={"overflow": "hidden"})


class ProfileView:
    """The series view of a depth-profile sample entry; ``panel`` goes in the card in place of the guided steps."""

    def __init__(self, section: XpsSection) -> None:
        self.s = section
        self.header = pn.pane.HTML("", margin=(16, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-xps-profile-header"])
        self.cycles_plot = _plot("kabal-xps-profile-cycles")
        self.trend_mode = pn.widgets.RadioButtonGroup(
            name="Show", options=[TREND_RELATIVE, TREND_AREA, TREND_ATOMIC], value=TREND_RELATIVE, button_type="default", margin=0,
            stylesheets=[SEGMENTED_CSS], css_classes=["kabal-xps-profile-trend-mode"],
        )  # fmt: skip
        self.trend_note = pn.pane.HTML("", margin=(4, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-xps-profile-trend-note"])
        self.trend_plot = _plot("kabal-xps-profile-trend")
        self.fit_btn = pn.widgets.Button(
            name="Fit every cycle", button_type="primary", margin=0, stylesheets=[LARGE_BUTTON_CSS], css_classes=["kabal-xps-profile-fit"],
            description="Fit each cycle with the components of cycle 0 (step ③) as the template, one after the other",
        )  # fmt: skip
        self.fit_status = pn.pane.HTML("", margin=(4, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-xps-profile-fit-status"])
        self.shares_plot = _plot("kabal-xps-profile-shares")
        self.shares_box = _box(self.shares_plot)
        self.table = pn.pane.HTML("", margin=(8, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-xps-profile-table"])
        # ---- calibration by cycle (answer 3 of the 14e review): "from cycle N use reference X"
        w = {"margin": (0, 8, 0, 0)}
        self.rule_cycle = pn.widgets.Select(name="From cycle", options={}, width=200, css_classes=["kabal-xps-rule-cycle"], **w)
        self.rule_ref = pn.widgets.Select(name="use the reference", options={}, width=280, css_classes=["kabal-xps-rule-ref"], **w)
        self.rule_value = pn.widgets.TextInput(
            name="C 1s at (eV)", value=f"{DEFAULT_C1S_EV:g}", width=110, css_classes=["kabal-xps-rule-value"], **w
        )
        self.rule_add = pn.widgets.Button(
            name="Set rule", margin=(22, 8, 0, 0), css_classes=["kabal-xps-rule-add"],
            stylesheets=[OUTLINE_CSS],
        )  # fmt: skip
        self.rule_remove = pn.widgets.Button(
            name="Remove the rule of that cycle", margin=(22, 0, 0, 0), css_classes=["kabal-xps-rule-remove"],
            stylesheets=[OUTLINE_CSS + ".bk-btn { color: #b91c1c !important; }"],
        )  # fmt: skip
        self.rules_list = pn.pane.HTML("", margin=(8, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-xps-rules"])
        self.rules_box = pn.Column(
            pn.pane.HTML(HEADING.format("Calibration by cycle"), margin=(16, 0, 0, 0)),
            pn.pane.HTML(HELP.format("Cycle 0 (and every cycle before the first rule) uses the sample's calibration (the chip above). "
                                     "From a cycle on, another reference can take over, e.g. one of your presets once the "
                                     "adventitious carbon is sputtered away."), margin=(4, 0, 8, 0)),
            pn.FlexBox(self.rule_cycle, self.rule_ref, self.rule_value, self.rule_add, self.rule_remove, margin=0,
                       align_items="flex-end", styles={"flex-wrap": "wrap"}),
            self.rules_list, margin=0, sizing_mode="stretch_width", css_classes=["kabal-xps-profile-rules"],
        )  # fmt: skip
        self.panel = pn.Column(
            self.header,
            pn.pane.HTML(HEADING.format("Cycles of the region shown"), margin=(16, 0, 0, 0)),
            pn.pane.HTML(HELP.format("One curve per sputter cycle, each on its own calibrated axis: the calibration of cycle 0 is "
                                     "measured again on every cycle (one shift per cycle)."), margin=(4, 0, 0, 0)),
            _box(self.cycles_plot),
            pn.pane.HTML(HEADING.format("Every line over the cycles"), margin=(16, 0, 0, 0)),
            pn.pane.HTML(HELP.format("The area of each line (data − its step ② background, computed on every cycle). Atomic % uses "
                                     "the sensitivity factors and Include ticks of step ④."), margin=(4, 0, 8, 0)),
            self.trend_mode, self.trend_note, _box(self.trend_plot),
            pn.pane.HTML(HEADING.format("Chemical states over the cycles"), margin=(16, 0, 0, 0)),
            pn.pane.HTML(HELP.format("Fit every cycle: the components fitted on cycle 0 (step ③) are the template; each cycle starts "
                                     "from the one before. Names given in step ③ apply to every cycle."), margin=(4, 0, 8, 0)),
            self.fit_btn, self.fit_status, self.shares_box,
            pn.pane.HTML(HEADING.format("Cycles"), margin=(16, 0, 0, 0)), self.table, self.rules_box,
            margin=0, sizing_mode="stretch_width", visible=False, css_classes=["kabal-xps-profile"],
        )  # fmt: skip
        self.trend_mode.param.watch(lambda _e: self.s._safe(self.draw_trend), "value")
        self.fit_btn.on_click(lambda _e: self.s._safe(self.fit_every_cycle))
        self.rule_add.on_click(lambda _e: self.s._safe(self.add_rule))
        self.rule_remove.on_click(lambda _e: self.s._safe(self.remove_rule))
        self.rule_ref.param.watch(lambda _e: self._show_rule_value(), "value")
        self._presets: list[Any] = []
        self._info: dict[str, Any] = {}

    # ------------------------------------------------------------------------------------------------------------ context

    @property
    def _ctx(self) -> tuple[Any, str, str] | None:
        store, acq, key = self.s.store, self.s.acquisition, self.s.current_region
        if store is None or acq is None or key is None:
            return None
        return store, acq.acq_id, key

    # ------------------------------------------------------------------------------------------------------------ drawing

    def draw(self) -> None:
        """Fill the whole view for the sample and region shown."""
        ctx = self._ctx
        if ctx is None:
            return
        store, aid, _key = ctx
        self._info = store.profile_info(aid)
        self.header.object = self._header_html()
        self._fill_rules()
        self.draw_cycles()
        self.draw_trend()
        self.draw_shares()

    def _header_html(self) -> str:
        info = self._info
        bits = [f"<b>{html.escape(info['kind_label'])}</b> depth profile", f"{info['n_cycles']} cycles"]
        bits.append(f"SputterMode {html.escape(info.get('sputter_mode') or '(not stated)')}")
        if info.get("source_text"):
            bits.append(f"ion source (as in the header): <code>{html.escape(info['source_text'], quote=False)}</code>")
        times = (
            f"times decoded from the file are <b>{UNVERIFIED}</b>" if info.get("times_s")
            else "no time per cycle in the file: the axis is the cycle number"
        )  # fmt: skip
        bits.append(times)
        note = info.get("note")
        note_html = (
            f"<div class='kabal-xps-profile-note' style='font-size:12.5px; line-height:1.4; color:#92400e; background:#fef3c7; "
            f"border-radius:6px; padding:6px 10px; margin-top:8px;'>{html.escape(note)}</div>" if note else ""
        )  # fmt: skip
        return (
            f"<div style='font-size:13px; line-height:1.45; color:#3f4247;'>{' · '.join(bits)}. The guided steps work on "
            f"<b>cycle {info.get('template_cycle', 0)}</b>, the template of this view (choose it in the box above).</div>{note_html}"
        )

    def _source_for_title(self) -> str | None:
        """The ion source in plot titles ("sputtered with Ar+ '…'") only for a sputtered series."""
        return self._info.get("source_text") if self._info.get("sputtered") else None

    def draw_cycles(self) -> None:
        ctx = self._ctx
        if ctx is None:
            return
        store, aid, key = ctx
        region = next((r for r in self.s.regions if r.key == key), None)
        if region is None:
            self.cycles_plot.object = message_figure("Choose a region")
            return
        n = int(self._info["n_cycles"])
        data = [store.key_data(key, c) for c in range(n)]
        be = data[0][0]
        ys = np.stack([d[1] for d in data])  # every cycle of a region shares its energy axis (one region table row)
        cals = store.cycle_calibrations(aid)
        calibrated = self.s.axis_toggle.value == "Calibrated"
        shifts = [c.shift_eV if c.ok else 0.0 for c in cals]
        fig = build_profile_region_figure(
            be, ys, f"{region.line} · {self.s.acquisition.name if self.s.acquisition else ''}", self._source_for_title(),
            self._info.get("note"), self._info.get("times_s"), shifts, calibrated,
        )  # fmt: skip
        if calibrated:  # the reference of every cycle, written in the figure (an exported figure keeps it)
            fig.add_annotation(
                text="Calibration: " + self.schedule_text(), xref="paper", yref="paper", x=1, y=1.0, xanchor="right", yanchor="top",
                showarrow=False, font={"size": 10, "color": "#475569"}, align="right", bgcolor="rgba(255,255,255,0.8)",
            )  # fmt: skip
        self.cycles_plot.object = fig
        self._fill_table(cals)

    def schedule_text(self) -> str:
        """``cycle 0: C 1s → 284.8 eV · from cycle 1: preset “S 2p3/2” → 161.6 eV`` (what applies to which cycles)."""
        ctx = self._ctx
        if ctx is None:
            return ""
        store, aid, _key = ctx
        rules = store.calibration_rules(aid)
        first = rules[0][0] if rules else int(self._info.get("n_cycles", 1))
        head = "cycle 0" if first == 1 else (f"cycles 0–{first - 1}" if rules else "every cycle")
        parts = [f"{head}: {store.calibration_label(store.require_entry(aid).calibration)}"]
        parts += [f"from cycle {c}: {store.calibration_label(cal)}" for c, cal in rules]
        return " · ".join(parts)

    def draw_trend(self) -> None:
        ctx = self._ctx
        if ctx is None:
            return
        store, aid, _key = ctx
        prof = store.profile_areas(aid)
        mode = self.trend_mode.value
        series: list[tuple[str, list[float | None]]] = []
        notes = []
        for r in prof["lines"]:
            if mode == TREND_RELATIVE:
                series.append((r["line"], r["relative"]))
            elif mode == TREND_AREA:
                series.append((r["line"], r["areas"]))
            elif r["included"]:
                series.append((r["line"], r["atomic_pct"]))
            notes.extend(r["notes"])
        y_title = {TREND_RELATIVE: "Area ÷ area of cycle 0", TREND_AREA: "Area (c/s·eV)", TREND_ATOMIC: "Atomic %"}[mode]
        msg = []
        if mode == TREND_ATOMIC and prof["atomic_blocked"]:
            msg.append(f"No atomic %: {html.escape(prof['atomic_blocked'])}.")
            series = []
        if notes:
            msg.append("No area for " + html.escape("; ".join(notes[:4])) + ("…" if len(notes) > 4 else ""))
        self.trend_note.object = AMBER.format(" ".join(msg)) if msg else ""
        name = self.s.acquisition.name if self.s.acquisition else ""
        self.trend_plot.object = build_profile_trend_figure(
            self._info["tick_labels"], series, y_title, f"Lines of {name} over the cycles", self._info.get("note")
        )

    def draw_shares(self) -> None:
        ctx = self._ctx
        if ctx is None:
            return
        store, aid, key = ctx
        line = store.region_line(aid, key) or key
        template = store.fit_model(aid, key)
        self.fit_btn.disabled = not template.components
        shares = store.profile_shares(aid, key)
        if not template.components:
            self.fit_status.object = AMBER.format(
                f"{html.escape(line)} has no components yet: fit cycle 0 in ③ Fit (Guided steps) first; they are the template."
            )
        elif not shares["cycles"]:
            self.fit_status.object = HELP.format(f"Not fitted over the cycles yet: press Fit every cycle ({html.escape(line)}).")
        elif shares["stale"]:
            self.fit_status.object = AMBER.format(f"Outdated ({html.escape(shares['stale'])}): press Fit every cycle.")
        else:
            flagged = [f"cycle {c}: {', '.join(names)}" for c, names in enumerate(shares["not_significant"]) if names]
            failed = [str(c) for c, row in enumerate(shares["cycles"]) if row is None]
            bits = [f"✓ {len(shares['cycles'])} cycles fitted with the template of cycle 0."]
            if flagged:
                bits.append("Not significant (area < 3σ): " + "; ".join(flagged) + ".")
            if failed:
                bits.append(f"No fit for cycle {', '.join(failed)}.")
            color = "#15803d" if not (flagged or failed) else "#b45309"
            self.fit_status.object = f"<div style='font-size:12.5px; line-height:1.4; color:{color};'>{html.escape(' '.join(bits))}</div>"
        self.shares_box.visible = bool(shares["cycles"])
        if shares["cycles"]:
            self.shares_plot.object = build_profile_shares_figure(
                self._info["tick_labels"], shares["states"], shares["cycles"], f"{line}: chemical states over the cycles",
                self._info.get("note"),
            )  # fmt: skip
        self._shares = shares

    def _fill_table(self, cals: list[Any]) -> None:
        ticks = self._info["tick_labels"]
        ctx = self._ctx
        fits: list[dict[str, Any]] = []
        if ctx is not None:
            store, aid, key = ctx
            fits, _why = store.profile_fit_status(aid, key)
        rows = []
        template = int(self._info.get("template_cycle", 0))
        for c, tick in enumerate(ticks):
            time = tick.split(" · ", 1)[1] if " · " in tick else "—"
            res = cals[c] if c < len(cals) else None
            used = store.cycle_calibration(aid, c) if ctx is not None else None
            ref = store.calibration_label(used) if (ctx is not None and used is not None) else "—"
            if used is None or used.reference == "none":
                cal = "not calibrated"
            elif res is not None and res.ok:
                cal = f"{res.shift_eV:+.2f} eV".replace("-", "−")
            else:
                cal = f"<span style='color:#b45309;'>no shift: {html.escape(res.message if res else '?')}</span>"
            fit = fits[c] if c < len(fits) else None
            if fit is None:
                quality = "—"
            elif not fit.get("ok"):
                quality = "<span style='color:#b45309;'>no fit</span>"
            else:
                chi = (fit.get("metrics") or {}).get("chi2_red")
                quality = f"χ²/dof {chi:.2f}" if isinstance(chi, int | float) else "fitted"
            mark = " <b style='color:#1f3a5f;'>template</b>" if c == template else ""
            rows.append(
                f"<tr><td>{c}{mark}</td><td>{html.escape(time)}</td><td>{html.escape(ref)}</td><td>{cal}</td><td>{quality}</td></tr>"
            )
        th = "style='text-align:left; padding:4px 16px 4px 0; color:#5b5e64; font-weight:600; border-bottom:1px solid #e3e1dc;'"
        self.table.object = (
            "<table style='font-size:13px; border-collapse:collapse;' cellpadding='3'>"
            f"<tr><th {th}>Cycle</th><th {th}>Time (as decoded)</th><th {th}>Reference</th><th {th}>Calibration shift</th>"
            f"<th {th}>Fit of the region shown</th></tr>"
            + "".join(rows) + "</table>"
            + HELP.format(f"Times are {UNVERIFIED}: whether cycle 0 is the unsputtered surface is not stated in the file. A cycle whose "
                          "calibration peak cannot be measured keeps no shift (never interpolated).")
        )  # fmt: skip

    # ------------------------------------------------------------------------------------------------------------ calibration rules

    def _fill_rules(self) -> None:
        ctx = self._ctx
        if ctx is None:
            return
        store, aid, _key = ctx
        n = int(self._info.get("n_cycles", 1))
        ticks = self._info.get("tick_labels") or [str(i) for i in range(n)]
        self._presets = store.list_presets()
        refs = {"C 1s (adventitious carbon)": "c1s", "No calibration (as measured)": "none"}
        refs.update({f"Preset “{p.name}” · {p.line} {p.reference_eV:g} eV": f"preset:{p.preset_id}" for p in self._presets})
        self.rule_cycle.options = {ticks[c]: c for c in range(1, n)}
        self.rule_ref.options = refs
        if self.rule_ref.value not in refs.values():
            self.rule_ref.value = "c1s"
        self.rules_box.visible = n > 1
        self._show_rule_value()
        rules = store.calibration_rules(aid)
        self.rules_list.object = HELP.format(html.escape("Applies: " + self.schedule_text())) if rules else HELP.format(
            "No rule: every cycle uses the sample's calibration."
        )

    def _show_rule_value(self) -> None:
        self.rule_value.visible = self.rule_ref.value == "c1s"

    def _rule_calibration(self) -> Calibration:
        ref = self.rule_ref.value or "c1s"
        if ref == "none":
            return Calibration()
        if ref == "c1s":
            from kabal.ui.xps_section import parse_ev

            v = parse_ev(self.rule_value.value)
            return Calibration("c1s", reference_eV=v if v is not None else DEFAULT_C1S_EV)
        pid = ref.split(":", 1)[1]
        preset = next((p for p in self._presets if p.preset_id == pid), None)
        if preset is None:
            raise XpsStoreError("That preset no longer exists.")
        return preset.calibration(None)  # the profile's region of the preset's line is found when the shift is computed

    def add_rule(self) -> None:
        ctx = self._ctx
        if ctx is None or self.rule_cycle.value is None:
            return
        store, aid, _key = ctx
        c = int(self.rule_cycle.value)
        rules = [(k, cal) for k, cal in store.calibration_rules(aid) if k != c] + [(c, self._rule_calibration())]
        store.set_calibration_rules(aid, rules)
        self.s._refresh_record()
        self.s._notify("success", f"From cycle {c}: {store.calibration_label(self._rule_calibration())}.")
        self.draw()

    def remove_rule(self) -> None:
        ctx = self._ctx
        if ctx is None or self.rule_cycle.value is None:
            return
        store, aid, _key = ctx
        c = int(self.rule_cycle.value)
        rules = store.calibration_rules(aid)
        if not any(k == c for k, _ in rules):
            self.s._notify("info", f"No rule starts at cycle {c}.")
            return
        store.set_calibration_rules(aid, [(k, cal) for k, cal in rules if k != c])
        self.s._refresh_record()
        self.draw()

    # ------------------------------------------------------------------------------------------------------------ actions

    def fit_every_cycle(self) -> None:
        ctx = self._ctx
        if ctx is None:
            return
        store, aid, key = ctx
        try:
            results = store.fit_profile(aid, key)
        except XpsStoreError as exc:
            self.s._notify("warning", str(exc))
            self.draw_shares()
            return
        ok = sum(1 for r in results if r.ok)
        self.s._notify("success" if ok == len(results) else "warning", f"Fitted {ok} of {len(results)} cycles.")
        self.draw_shares()
        self.draw_cycles()


__all__ = ["TREND_AREA", "TREND_ATOMIC", "TREND_RELATIVE", "ProfileView"]
