"""The "Identify peaks" controls (XRD Part 4, 2026-11-19), shared by Compare (cascade and "vs state of charge") and the XRD workspace's
Phases tab: the toggle, the matching settings, the ranked list of phases, the table of matches and its CSV export.

The figures draw the symbols (``xrd_render.identify_scan`` / ``identification_marks``); this module only holds the widgets and turns the
results into HTML and CSV. The settings travel in the PlotSpec as ``analysis.identify`` (:meth:`IdentifyControls.settings`).
"""

from __future__ import annotations

import html
import io
import logging
from collections.abc import Callable
from typing import Any

import panel as pn

from kabal.core.xrd.identify import CAVEAT, Identification, match_rows, rows_to_csv

logger = logging.getLogger(__name__)

#: the "Internal standard" choice for none
NO_STANDARD = "None"

_SYMBOL_GLYPH = {
    "circle": "●", "triangle-up": "▲", "square": "■", "diamond": "◆", "star": "★", "pentagon": "⬟", "hexagon": "⬢",
    "triangle-down": "▼", "cross": "✚", "x": "✖",
}  # fmt: skip


class IdentifyControls:
    """Widgets of "Identify peaks". ``on_change`` is called when a setting changes (the host redraws); ``on_estimate`` returns the
    zero shift estimated from the known phases (or None) for the "Estimate" button."""

    def __init__(self, on_change: Callable[[], None], on_estimate: Callable[[], float | None] | None = None, css: str = "kabal-xrd-id",
                 results_apart: bool = False, unidentified_default: bool = False) -> None:  # fmt: skip
        """``results_apart`` (Compare, 2026-11-20): ``box`` holds only the controls; the results (ranked phases, the table of matches, the
        CSV and the caveat) are in ``results_box``, which the host puts full width under the plot. Without it (the XRD workspace's
        Phases tab) everything is in ``box``."""
        self._on_change = on_change
        self._on_estimate = on_estimate
        self._silent = False
        self.results_apart = results_apart
        w = {"margin": 0, "sizing_mode": "stretch_width"}
        self.enabled = pn.widgets.Checkbox(name="Identify peaks", value=False, margin=0, css_classes=[f"{css}-toggle"])
        self.tolerance = pn.widgets.FloatInput(
            name="Tolerance ± (°2θ, Cu Kα)", value=0.15, start=0.001, end=5.0, step=0.01, css_classes=[f"{css}-tol"],
            description="Matched in Q (Å⁻¹), so Cu and Mo scans agree: the window is ± this many degrees 2θ for Cu Kα1, converted to Q at each reflection.",
            **w,
        )  # fmt: skip
        self.zero_shift = pn.widgets.FloatInput(
            name="Zero shift (°2θ)", value=0.0, start=-5.0, end=5.0, step=0.01, css_classes=[f"{css}-zero"],
            description="Subtracted from the observed 2θ before matching (a sample-height or instrument offset).", **w,
        )  # fmt: skip
        self.estimate = pn.widgets.Button(
            name="Estimate from known phases", button_type="light", margin=(4, 0, 0, 0), css_classes=[f"{css}-estimate"],
            sizing_mode="stretch_width", description="The median offset of the known phases' matched lines (±0.3°): a hint, check it.",
        )  # fmt: skip
        self.k = pn.widgets.IntInput(
            name="Strongest lines checked (k)", value=5, start=1, end=50, css_classes=[f"{css}-k"],
            description="Coverage: of the k strongest expected reflections inside the scanned range, how many are found. One or two "
                        "missing (preferred orientation) cost half.",
            **w,
        )  # fmt: skip
        self.use_intensity = pn.widgets.Checkbox(
            name="Intensity agreement (low weight)", value=True, margin=0, css_classes=[f"{css}-intensity"],
        )
        self.threshold = pn.widgets.FloatInput(
            name="Likely present at score ≥", value=0.5, start=0.0, end=1.0, step=0.05, css_classes=[f"{css}-threshold"],
            description="Bold in the ranked list. Every phase with a matched peak is drawn; hide one with its toggle under Show on the plot.",
            **w,
        )  # fmt: skip
        # round 1123d: what is drawn: "?" on the peaks no phase explains, and one show / hide toggle per reference phase
        self.unidentified_default = bool(unidentified_default)
        self.show_unknown = pn.widgets.Checkbox(
            name="Show unidentified peaks (?)", value=self.unidentified_default, margin=0, css_classes=[f"{css}-unknown"],
        )
        # round 1123g: noise-based detection, the cross-scan tracking of weak peaks and whether they enter the semi-quantification
        self.sensitivity = pn.widgets.FloatInput(
            name="Peak sensitivity (N σ)", value=4.0, start=2.0, end=10.0, step=0.5, css_classes=[f"{css}-sensitivity"],
            description="A peak must stand N local noise σ above its surroundings (prominence ≥ N·σ, σ from the residual after a smooth "
                        "curve, per 2° window). Never relative to the scan's maximum: a small peak next to a huge one is found the same way.",
            **w,
        )  # fmt: skip
        self.min_width = pn.widgets.FloatInput(
            name="Min width (°2θ)", value=0.05, start=0.0, end=2.0, step=0.01, css_classes=[f"{css}-min-width"],
            description="A peak narrower than this (FWHM) is a spike, not a reflection.", **w,
        )  # fmt: skip
        self.track = pn.widgets.Checkbox(
            name="Track reflections across scans", value=True, margin=0, css_classes=[f"{css}-track"],
        )
        self.include_weak = pn.widgets.Checkbox(
            name="Include weak peaks (semi-quantification)", value=False, margin=0, css_classes=[f"{css}-include-weak"],
        )
        self.counts = pn.pane.HTML("", margin=0, sizing_mode="stretch_width", css_classes=[f"{css}-counts"])
        # 1123h: how weak (tracked) peaks are drawn: hollow with a "(weak)" legend entry, like the detected ones, or not at all
        self.weak_style = pn.widgets.RadioButtonGroup(
            name="Weak peaks", options={"Hollow": "hollow", "Same as detected": "same", "Hide": "hide"}, value="hollow",
            button_type="default", margin=0, sizing_mode="stretch_width", css_classes=[f"{css}-weak-style"],
            description="Weak peaks: reflections found in this scan only at 2σ, tracked from the scans where they were detected.",
        )  # fmt: skip
        self.weak_head = pn.pane.HTML("<div style='font-size:12px;font-weight:600;color:#475569;'>Weak peaks</div>", margin=0,
                                      sizing_mode="stretch_width")  # fmt: skip
        self._hidden: set[str] = set()
        self._phase_toggles: dict[str, pn.widgets.Checkbox] = {}
        self.phase_box = pn.Column(margin=0, sizing_mode="stretch_width", css_classes=[f"{css}-phase-toggles"])
        self.show_head = pn.pane.HTML("<div style='font-size:12px;font-weight:600;color:#475569;'>Show on the plot</div>", margin=0,
                                      sizing_mode="stretch_width")  # fmt: skip
        self.known = pn.widgets.MultiChoice(
            name="Known present (matched first)", options={}, value=[], css_classes=[f"{css}-known"],
            description="These phases take their peaks first (e.g. the electrolyte); the others are matched only on the remaining peaks.",
            **w,
        )  # fmt: skip
        self.shown = pn.widgets.MultiChoice(
            name="Always count as likely present", options={}, value=[], css_classes=[f"{css}-shown"],
            description="Bold in the ranked list whatever their score (every phase with a matched peak is drawn anyway).", **w,
        )  # fmt: skip
        # 2026-11-20: the phase the semi-quantification divides by ("Relative to internal standard"); it is also matched first
        self.standard = pn.widgets.Select(
            name="Internal standard", options={NO_STANDARD: ""}, value="", css_classes=[f"{css}-standard"],
            description="A phase present in every sample in a constant amount (e.g. the electrolyte LPSCl). It takes its peaks first, like a "
                        "known phase; the semi-quantification under the plot can divide every phase's area by its area.",
            **w,
        )  # fmt: skip
        self.standard.visible = results_apart  # only Compare has the semi-quantification
        #: a known phase or the internal standard that is not loaded (not ticked, or gone from the library): "Load a CIF for … first"
        self.warn = pn.pane.HTML("", margin=0, sizing_mode="stretch_width", css_classes=[f"{css}-warn"])
        self._names: dict[str, str] = {}  # every reference the host knows: id -> name (to name a marked phase that is not loaded)
        self.scan = pn.widgets.Select(name="Results for", options={}, css_classes=[f"{css}-scan"], visible=False, **w)
        # ONE pane for the ranked list and the table: two panes that change height together overlapped in the browser (1280 px)
        self.ranked = pn.pane.HTML("", margin=0, sizing_mode="stretch_width", css_classes=[f"{css}-ranked"])
        self.table = self.ranked
        self.download = pn.widgets.FileDownload(
            callback=self._csv, filename="identified_peaks.csv", label="Export matches (CSV)", button_type="light", margin=(4, 0, 0, 0),
            sizing_mode="stretch_width", css_classes=[f"{css}-csv"], disabled=True,
        )  # fmt: skip
        self.caveat = pn.pane.HTML(
            f"<div style='font-size:11px;color:#92400e;'>{html.escape(CAVEAT)}</div>", margin=0, sizing_mode="stretch_width"
        )
        if results_apart:  # under the plot a full-width button would span the page
            self.download.sizing_mode, self.download.width = "fixed", 220
        self.estimate_msg = pn.pane.HTML("", margin=0, sizing_mode="stretch_width", css_classes=[f"{css}-estimate-msg"])
        controls = (self.show_head, self.show_unknown, self.phase_box, self.sensitivity, self.min_width, self.counts, self.track,
                    self.weak_head, self.weak_style, self.include_weak, self.known, self.standard, self.warn, self.tolerance, self.zero_shift, self.estimate, self.estimate_msg,
                    self.k, self.use_intensity, self.threshold, self.shown)  # fmt: skip
        results = (self.scan, self.ranked, self.download, self.caveat)
        self.results_box = pn.Column(
            *(results if results_apart else ()), margin=0, sizing_mode="stretch_width", css_classes=[f"{css}-results-box"],
            styles={"gap": "6px", "flex-shrink": "0", "max-height": "none"},
        )  # fmt: skip
        hint = pn.pane.HTML("<div style='font-size:11.5px;color:#475569;'>The ranked phases and the table of matches are under the plot.</div>",
                            margin=0, sizing_mode="stretch_width", css_classes=[f"{css}-results-hint"])  # fmt: skip
        self.settings_box = pn.Column(
            *controls, *((hint,) if results_apart else results), margin=(4, 0, 0, 0), sizing_mode="stretch_width", visible=False,
            styles={"flex-shrink": "0", "max-height": "none"},
        )  # fmt: skip
        self.box = pn.Column(self.enabled, self.settings_box, margin=(6, 0, 0, 0), sizing_mode="stretch_width", css_classes=[css],
                             styles={"flex-shrink": "0", "max-height": "none"})  # fmt: skip
        self._results: dict[str, tuple[str, Identification]] = {}
        self._styles: dict[str, tuple[str, str]] = {}
        for wd in (self.enabled, self.tolerance, self.zero_shift, self.k, self.use_intensity, self.threshold, self.known, self.shown,
                   self.standard, self.show_unknown, self.sensitivity, self.min_width, self.track, self.include_weak,
                   self.weak_style):  # fmt: skip
            wd.param.watch(self._changed, "value")
        self.scan.param.watch(lambda _e: self._render_results(), "value")
        self.estimate.on_click(lambda _e: self._estimate())

    # ------------------------------------------------------------------------------------------------------------- settings

    def _changed(self, _event: Any) -> None:
        self.settings_box.visible = bool(self.enabled.value)
        if not self._silent:
            self._on_change()

    def _not_loaded_label(self, rid: str) -> str:
        return f"{self._names.get(rid, rid)} (not loaded)"

    def _marked_options(self, options: dict[str, str], marked: list[str]) -> dict[str, str]:
        """``options`` plus the marked values that are not among them (labelled "not loaded"): they stay marked, and warned about."""
        out = dict(options)
        for v in marked:
            if v and v not in out.values():
                out[self._not_loaded_label(v)] = v
        return out

    def set_phases(self, options: dict[str, str], names: dict[str, str] | None = None, styles: dict[str, tuple[str, str]] | None = None) -> None:
        """The checked references (label -> id): the choices of "Known present", "Internal standard" and "Always show". Since 2026-11-20 a
        phase marked known present or internal standard that is no longer checked stays marked, labelled "(not loaded)" (the host
        warns: "Load a CIF for … first"); "Always show" drops it. ``names``: every reference the host knows (id -> name)."""
        if names is not None:
            self._names = dict(names)
        self._silent = True
        try:
            self.known.options = self._marked_options(options, list(self.known.value))
            self.shown.options = dict(options)
            self.shown.value = [v for v in self.shown.value if v in options.values()]
            std = self.standard.value or ""
            self.standard.options = {NO_STANDARD: "", **self._marked_options(options, [std])}
        finally:
            self._silent = False
        self._build_phase_toggles(options, styles)

    def _build_phase_toggles(self, options: dict[str, str], styles: dict[str, tuple[str, str]] | None = None) -> None:
        """One show / hide toggle per checked reference (label -> id, in the order of the figure's styles): its symbol in its colour,
        then a checkbox named after it (ticked = drawn). Round 1123d."""
        from kabal.ui.xrd_render import phase_styles

        styles = styles or phase_styles(list(options.values()))  # 1123h: the host passes each phase's stored (stable) style
        key = (list(options.items()), sorted(styles.items()))
        if key == getattr(self, "_toggle_options", None):
            return  # the same phases: keep the widgets (every redraw calls set_phases)
        self._toggle_options = key
        rows, toggles = [], {}
        for label, rid in options.items():
            color, symbol = styles.get(rid, ("#111827", "circle"))
            glyph = pn.pane.HTML(f"<span style='color:{color};font-size:14px;'>{_SYMBOL_GLYPH.get(symbol, '●')}</span>", margin=(0, 4, 0, 0),
                                 width=16, css_classes=["kabal-xrd-id-phase-glyph"])  # fmt: skip
            box = pn.widgets.Checkbox(name=label, value=rid not in self._hidden, margin=0, css_classes=["kabal-xrd-id-phase-toggle"])
            box.param.watch(lambda e, rid=rid: self._toggle_phase(rid, bool(e.new)), "value")
            toggles[rid] = box
            rows.append(pn.Row(glyph, box, margin=0, styles={"align-items": "center"}))
        self._phase_toggles = toggles
        self.phase_box.objects = rows

    def _toggle_phase(self, rid: str, drawn: bool) -> None:
        if drawn:
            self._hidden.discard(rid)
        else:
            self._hidden.add(rid)
        if not self._silent:
            self._on_change()

    def hidden(self) -> list[str]:
        """The reference ids whose markers are hidden (in the order of the toggles, then any not loaded)."""
        order = [r for r in self._phase_toggles if r in self._hidden]
        return order + sorted(r for r in self._hidden if r not in self._phase_toggles)

    def not_loaded(self, available: set[str]) -> list[tuple[str, str]]:
        """``[(id, name)]`` of the phases marked known present or internal standard that are not in ``available`` (the references that
        can be matched), in the order they are marked."""
        out: list[tuple[str, str]] = []
        for rid in [*self.known.value, *([self.standard.value] if self.standard.value else [])]:
            if rid not in available and all(rid != r for r, _n in out):
                out.append((rid, self._names.get(rid, rid)))
        return out

    def show_not_loaded(self, missing: list[tuple[str, str]]) -> list[str]:
        """Show the "Load a CIF for <phase> to explain its peaks first" warnings next to the controls; returns them (for the notes)."""
        msgs = [missing_cif_message(name) for _rid, name in missing]
        style = "font-size:12px;color:#92400e;background:#fef3c7;border-radius:4px;padding:2px 6px;margin-bottom:2px;"
        self.warn.object = "".join(f"<div class='kabal-xrd-id-warn-msg' style='{style}'>{html.escape(m)}</div>" for m in msgs)
        return msgs

    def settings(self) -> dict[str, Any]:
        """``analysis.identify`` of the PlotSpec."""
        return {
            "enabled": bool(self.enabled.value), "tolerance_deg": float(self.tolerance.value or 0.15),
            "zero_shift_deg": float(self.zero_shift.value or 0.0), "k": int(self.k.value or 5), "use_intensity": bool(self.use_intensity.value),
            "threshold": float(self.threshold.value if self.threshold.value is not None else 0.5), "known": list(self.known.value),
            "shown": list(self.shown.value), "internal_standard": self.standard.value or None,
            "show_unidentified": bool(self.show_unknown.value), "hidden": self.hidden(),
            "sensitivity": float(self.sensitivity.value or 4.0), "min_width_deg": float(self.min_width.value if self.min_width.value is not None else 0.05),
            "track": bool(self.track.value), "include_weak": bool(self.include_weak.value), "weak_style": self.weak_style.value or "hollow",
        }  # fmt: skip

    def apply(self, d: dict[str, Any] | None) -> None:
        """Show the settings of a panel being edited (no redraw)."""
        d = d or {}
        self._silent = True
        try:
            self.enabled.value = bool(d.get("enabled"))
            self.tolerance.value = float(d.get("tolerance_deg") or 0.15)
            self.zero_shift.value = float(d.get("zero_shift_deg") or 0.0)
            self.k.value = int(d.get("k") or 5)
            self.use_intensity.value = bool(d.get("use_intensity", True))
            self.threshold.value = float(d.get("threshold", 0.5))
            # a known phase or the standard of the panel that is not loaded here stays marked ("not loaded"), and is warned about
            known = [str(v) for v in d.get("known") or []]
            base = {k: v for k, v in dict(self.known.options).items() if v in known or not k.endswith("(not loaded)")}
            self.known.options = self._marked_options(base, known)
            self.known.value = known
            self.shown.value = [v for v in d.get("shown") or [] if v in self.shown.options.values()] if isinstance(self.shown.options, dict) else []
            std = str(d.get("internal_standard") or "")
            self.standard.options = {**self._marked_options(dict(self.standard.options), [std])}
            self.standard.value = std
            # 1123d: what is drawn (a panel saved before: "?" as the place's default, every phase drawn)
            unknown = d.get("show_unidentified")
            self.show_unknown.value = self.unidentified_default if unknown is None else bool(unknown)
            self._hidden = {str(v) for v in d.get("hidden") or []}
            self.sensitivity.value = float(d.get("sensitivity") or 4.0)  # 1123g; a panel saved before: the defaults
            self.min_width.value = float(d["min_width_deg"]) if d.get("min_width_deg") is not None else 0.05
            self.track.value = bool(d.get("track", True))
            self.include_weak.value = bool(d.get("include_weak", False))
            self.weak_style.value = d.get("weak_style") if d.get("weak_style") in ("hollow", "same", "hide") else "hollow"  # 1123h
            for rid, box in self._phase_toggles.items():
                box.value = rid not in self._hidden
        finally:
            self._silent = False
        self.settings_box.visible = bool(self.enabled.value)

    def _estimate(self) -> None:
        if self._on_estimate is None:
            return
        try:
            value = self._on_estimate()
        except Exception:  # never break the controls; logged and said
            logger.exception("Could not estimate the zero shift")
            value = None
        if value is None:  # next to the button (the results may be under the plot, out of sight)
            self.estimate_msg.object = ("<div style='font-size:12px;color:#9a3412;'>No zero shift could be estimated: mark a phase as known "
                                        "present whose lines are in the pattern.</div>")  # fmt: skip
            return
        self.estimate_msg.object = ""
        self.zero_shift.value = round(float(value), 3)  # redraws through the watcher

    # -------------------------------------------------------------------------------------------------------------- results

    def show_results(self, results: dict[str, tuple[str, Identification]], styles: dict[str, tuple[str, str]]) -> None:
        """The identifications of the scans drawn (``FigureOut.identifications``): the ranked list and the table of the chosen scan."""
        self._results, self._styles = dict(results), dict(styles)
        self.counts.object = counts_html(results)
        opts = {name: sid for sid, (name, _i) in results.items()}
        self._silent = True
        try:
            keep = self.scan.value if self.scan.value in opts.values() else (next(iter(opts.values())) if opts else None)
            self.scan.options = opts
            self.scan.value = keep
            self.scan.visible = len(opts) > 1
        finally:
            self._silent = False
        self._render_results()

    def _render_results(self) -> None:
        sid = self.scan.value
        if not self.enabled.value or sid not in self._results:
            self.ranked.object = ""
            self.download.disabled = True
            return
        _name, ident = self._results[sid]
        if self.results_apart:  # full width under the plot: the ranked phases and the table side by side (they wrap when narrow)
            self.ranked.object = (
                "<div class='kabal-xrd-id-results' style='display:flex;flex-wrap:wrap;gap:16px;align-items:flex-start;'>"
                f"<div style='flex:1 1 280px;min-width:240px;'>{ranked_html(ident, self._styles)}</div>"
                f"<div style='flex:2 1 420px;min-width:300px;'>{table_html(ident)}</div></div>"
            )
        else:
            self.ranked.object = f"<div class='kabal-xrd-id-results'>{ranked_html(ident, self._styles)}{table_html(ident)}</div>"
        self.download.disabled = False

    def _csv(self) -> io.StringIO:
        """Every identified scan's matches in one CSV (a ``scan`` column first)."""
        parts: list[str] = []
        for sid, (name, ident) in self._results.items():
            text = rows_to_csv(match_rows(ident), [f"scan: {name} ({sid})", f"wavelength: {ident.wavelength:.6g} Å", settings_line(ident)])
            parts.append(text)
        return io.StringIO("\n".join(parts) if parts else "# nothing identified\n")


def peak_counts(results: dict[str, tuple[str, Identification]]) -> list[tuple[str, int, int]]:
    """``[(scan name, detected peaks, weak peaks)]`` of the identified scans (round 1123g: the live count under the sensitivity)."""
    return [(name, len(ident.peaks), len(getattr(ident, "weak", []) or [])) for _sid, (name, ident) in results.items()]


def counts_html(results: dict[str, tuple[str, Identification]]) -> str:
    """"Detected peaks: scan1 12 · scan2 9 (+2 weak)" (empty when nothing is identified)."""
    rows = peak_counts(results)
    if not rows:
        return ""
    parts = [f"{html.escape(n)} {d}" + (f" (+{w} weak)" if w else "") for n, d, w in rows]
    return f"<div style='font-size:11.5px;color:#475569;'>Detected peaks: {' · '.join(parts)}</div>"


def missing_cif_message(name: str) -> str:
    """The warning for a phase marked known present / internal standard that is not loaded (2026-11-20, the user's wording)."""
    return f"Load a CIF for {name} to explain its peaks first"


def settings_line(ident: Identification) -> str:
    s = ident.settings
    return (f"tolerance ±{s.tolerance_deg:g}° 2θ (Cu Kα1, matched in Q), zero shift {s.zero_shift_deg:+g}°, k = {s.k_strongest}, "
            f"intensity term {'on' if s.use_intensity else 'off'}, threshold {s.threshold:g}")  # fmt: skip


def ranked_html(ident: Identification, styles: dict[str, tuple[str, str]]) -> str:
    """The phases ranked (known first), with their symbol, score and what the score is made of; shown phases in bold."""
    rows = []
    for s in ident.phases:
        color, symbol = styles.get(s.key, ("#111827", "circle"))
        glyph = _SYMBOL_GLYPH.get(symbol, "●")
        tag = " <span style='color:#475569;'>(known)</span>" if s.known else ""
        weight = "600" if s.shown else "400"
        rows.append(  # the reasons on a line of their own: the side panel is narrow (1280 px)
            f"<tr class='kabal-xrd-id-phase' style='font-weight:{weight};'><td style='color:{color};padding:2px 4px;'>{glyph}</td>"
            f"<td style='padding:2px 4px;'>{html.escape(s.name)}{tag}</td><td style='padding:2px 4px;text-align:right;'>{s.score:.2f}</td></tr>"
            f"<tr class='kabal-xrd-id-why'><td></td><td colspan='2' style='padding:0 4px 4px 4px;color:#475569;font-size:11px;'>"
            f"{html.escape(s.summary() if s.peaks_near else 'no match in this scan')}</td></tr>"
        )
    unmatched = len(ident.unmatched)
    foot = f"<div style='font-size:11px;color:#475569;'>{len(ident.peaks)} peaks; {unmatched} unexplained (“?”). Bold = likely present; every phase with a matched peak is drawn.</div>"
    return ("<table class='kabal-xrd-id-ranked' style='border-collapse:collapse;font-size:12px;width:100%;'><thead><tr>"
            "<th></th><th style='text-align:left;'>Phase</th><th style='text-align:right;'>Score</th></tr></thead><tbody>"
            + "".join(rows) + "</tbody></table>" + foot)  # fmt: skip


def table_html(ident: Identification, max_rows: int = 60) -> str:
    """The table of matches: 2θ obs, 2θ ref, Δ, hkl, phase, score and a note (ambiguous rows in italics; round 1123d: the note names
    every candidate of an ambiguous peak, and a phase without any matched peak has a "no match" row)."""
    rows = match_rows(ident)
    body = []
    for r in rows[:max_rows]:
        def cell(v: Any, fmt: str = "") -> str:
            return "" if v is None else (format(v, fmt) if fmt else html.escape(str(v)))

        style = "font-style:italic;color:#475569;" if r["ambiguous"] else ""
        body.append(
            f"<tr style='{style}'><td>{cell(r['two_theta_obs'], '.3f')}</td><td>{cell(r['two_theta_ref'], '.3f')}</td>"
            f"<td>{cell(r['delta'], '+.3f')}</td><td>{cell(r['hkl'])}</td><td>{cell(r['phase'])}</td><td>{cell(r['score'], '.2f')}</td>"
            f"<td class='kabal-xrd-id-note' style='font-size:11px;'>{cell(r.get('note') or None)}</td></tr>"
        )
    more = f"<div style='font-size:11px;color:#475569;'>… {len(rows) - max_rows} more rows in the CSV.</div>" if len(rows) > max_rows else ""
    head = "".join(f"<th style='text-align:left;padding:2px 4px;border-bottom:1px solid #cbd5e1;'>{h}</th>"
                   for h in ("2θ obs", "2θ ref", "Δ", "hkl", "phase", "score", "note"))  # fmt: skip
    return (f"<table class='kabal-xrd-id-table' style='border-collapse:collapse;font-size:11.5px;width:100%;margin-top:6px;'>"
            f"<thead><tr>{head}</tr></thead><tbody>{''.join(body)}</tbody></table>{more}")  # fmt: skip


__all__ = ["NO_STANDARD", "IdentifyControls", "missing_cif_message", "ranked_html", "settings_line", "table_html"]
