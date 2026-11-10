"""Controls and figure logic of the DRT evolution views (Phase 9b.2): Overlay | Cascade | Heatmap | Peak tracking.

Used by the DRT tab of the EIS workspace (one experiment) and by the Compare One-plot DRT (several experiments).
The owner (``DRTCard`` / ``CompareDRTCard``) supplies the groups of spectra, the stored track names and the
callbacks; this class holds the widgets, builds the figure of the chosen view, remembers the tracks it found (for
the track list and the exports) and never touches the database itself.
"""

from __future__ import annotations

import html
import io
import logging
from collections.abc import Callable
from typing import Any

import panel as pn
import plotly.graph_objects as go

from kabal.core.analysis.drt_display import COLOR_SCALES, parse_tau_range
from kabal.core.analysis.drt_tracking import (
    DIRECTIONS,
    FADE_ROBUST_SHARE,
    LINK_GATE_DECADES,
    MAX_GAP,
    EvoGroup,
    GroupTracks,
    SeriesSpectrum,
    Track,
    TrackName,
    assign_names,
    classify_label,
    display_name,
    track_series,
)
from kabal.storage.eis_export import build_heatmap_export, build_tracks_export
from kabal.ui.busy import _safe_execute
from kabal.ui.drt_evolution_plots import (
    HEATMAP_NOTE,
    ORDINAL_NOTE,
    X_MODES,
    build_cascade_figure,
    build_heatmap_figure,
    build_tracking_by_name_figure,
    build_tracking_figure,
    cascade_step,
    message_figure,
)

logger = logging.getLogger(__name__)

VIEWS = ["Overlay", "Cascade", "Heatmap", "Peak tracking"]
#: the PlotSpec kind of each view (the key of a DRT plot's look: curve colours, axis ranges; Phase 8d review round)
KIND_OF_VIEW = {"Overlay": "drt_overlay", "Cascade": "drt_cascade", "Heatmap": "drt_heatmap", "Peak tracking": "drt_tracking"}
SAME_LAMBDA_REQUIRED_NOTE = (
    "The heatmap and the peak tracks need the same λ for every spectrum, otherwise differences between "
    "columns would mix sample changes with regularisation changes."
)
MATCH_MODES = ["Match by name", "Per experiment"]
SCALE_NOTE = "One colour scale for both panels. Its upper end is the 99th percentile of γ outside the near-measurement-limit bands; larger values saturate."
SCALE_NOTE_COMPARE = "One colour scale for all panels of all experiments (so colours are comparable). Its upper end is the 99th percentile of γ outside the near-measurement-limit bands; larger values saturate."
_SMALL = "font-size:12px; color:#5b5e64;"
#: The side panel is a scrolling flex column: without this its sections shrink and overlap the next widget.
#: Panel gives every Column ``max-height: 100%``, which caps a long section at the panel height and draws its overflow
#: on top of the next widget: sections that can be long must not be capped.
NO_SHRINK = {"flex-shrink": "0", "max-height": "none"}
#: A track's label is a long line of facts: let it wrap instead of being cut off.
TRACK_LABEL_CSS = ":host label, label { white-space: normal !important; overflow: visible !important; text-overflow: clip !important; line-height: 1.25; font-size: 12px; }"


def _esc(text: str) -> str:
    """Escape a note for the HTML pane."""
    return html.escape(text)


def build_series(
    specs: list[Any], labels: dict[str, str], entries: dict[str, Any], display_labels: dict[str, str] | None = None
) -> list[SeriesSpectrum]:
    """Series spectra (label kind, cycle, time, E_dc, peaks, dense curve) of the spectra that have a DRT result.

    ``labels`` are the physical labels (classified into discharge / charge / before cycling); ``display_labels``
    optionally replaces the text shown in the plots (Compare prefixes the experiment name).
    """
    out: list[SeriesSpectrum] = []
    for s in specs:
        entry = entries.get(s.spectrum_id)
        if entry is None:
            continue
        lab = labels.get(s.spectrum_id) or f"Spectrum #{s.spectrum_index}"
        kind, cycle = classify_label(lab)
        r = entry.result
        out.append(
            SeriesSpectrum(
                s.spectrum_id, (display_labels or {}).get(s.spectrum_id, lab), kind, cycle, float(s.time_s),
                None if s.e_dc_V is None else float(s.e_dc_V), r.peaks(), r.tau, r.gamma,
                float(r.f_min_hz), float(r.f_max_hz),
            )
        )  # fmt: skip
    return out


def group_meta(entries: dict[str, Any], kk_opts: Any) -> list[str]:
    """Provenance lines for the exports of one experiment (lambda in use and how it was found, KK, engine)."""
    if not entries:
        return []
    results = [e.result for e in entries.values()]
    lams = sorted({r.lam for r in results})
    first = results[0]
    own = [(e.search if e.search is not None else e.result) for e in entries.values()]
    not_found = [o for o in own if o.lambda_criterion != "manual" and not o.lambda_found]
    lines = [
        f"lambda_criterion: {first.lambda_criterion}",
        "lambda_used: " + ", ".join(f"{v:.6g}" for v in lams),
        "lambda_same_for_all_spectra: " + ("yes" if len(lams) == 1 else "no"),
        f"lambda_found_inside_search_range: {'no (' + str(len(not_found)) + ' spectra on the grid boundary)' if not_found else 'yes'}",
        f"kk_threshold_pct: {kk_opts.threshold_pct:g}; kk_flagged_points_excluded: {'yes' if kk_opts.exclude_flagged else 'no'}",
        f"engine: {first.engine} {first.engine_version}",
    ]
    if not_found:
        lines.append(
            "WARNING: lambda criterion found no interior optimum; boundary value used; peak positions unreliable"
        )
    return lines


class EvolutionControls:
    """Widgets of the evolution views and the figure builder for the chosen view.

    ``compare=True`` adds the Compare options (match tracks by name, per-panel colour scale). ``on_change`` is
    called when a view option changed and the plot has to be drawn again.
    """

    def __init__(self, on_change: Callable[[], None], compare: bool = False) -> None:
        self._on_change = on_change
        self.compare = compare
        self.last_gts: list[GroupTracks] = []
        self.last_params: dict[str, Any] = {}
        self.last_heatmap: list[dict[str, Any]] = []
        #: Measured width (px) of the plot domain of the figure shown, when the owner knows it (sets the panel spacing)
        self.plot_width_px: float | None = None
        self._suspend = False
        self._reset_handler: Callable[[], None] | None = None

        self.view_sel = pn.widgets.Select(
            name="View",
            options=VIEWS,
            value="Overlay",
            sizing_mode="stretch_width",
            margin=0,
            css_classes=["kabal-drt-view"],
        )
        self.note = pn.pane.HTML("", margin=(2, 0, 0, 0), styles={"font-size": "12px", "color": "#5b5e64"})
        self.lambda_note = pn.pane.HTML(
            f"<div style='{_SMALL}'>{html.escape(SAME_LAMBDA_REQUIRED_NOTE)}</div>", margin=0, visible=False
        )

        # cascade
        self.offset_input = pn.widgets.FloatInput(name="Offset (Ω, empty = auto)", value=None, start=0.0, step=1.0, css_classes=["kabal-offset"],
                                                  sizing_mode="stretch_width", margin=0)  # fmt: skip
        # heatmap + tracking x axis
        self.x_sel = pn.widgets.Select(name="x axis", options=list(X_MODES), value="Cycle",
                                       sizing_mode="stretch_width", margin=0)  # fmt: skip
        self.track_x_sel = pn.widgets.Select(name="x axis", options=list(X_MODES), value="Cycle",
                                             sizing_mode="stretch_width", margin=0)  # fmt: skip
        self.true_spacing_chk = pn.widgets.Checkbox(
            name="True x spacing", value=False, margin=(4, 0, 0, 0), css_classes=["kabal-true-spacing"]
        )
        self.color_sel = pn.widgets.Select(name="Colour scale", options=list(COLOR_SCALES), value="sqrt",
                                           sizing_mode="stretch_width", margin=0)  # fmt: skip
        self.normalize_spec_chk = pn.widgets.Checkbox(
            name="Normalize per spectrum", value=False, margin=(4, 0, 0, 0), css_classes=["kabal-normalize-spectrum"]
        )
        self.scale_note = pn.pane.HTML(
            f"<div style='{_SMALL}'>" + _esc(SCALE_NOTE_COMPARE if compare else SCALE_NOTE) + "</div>", margin=0, css_classes=["kabal-colour-scale-note"],
        )  # fmt: skip
        # cascade + heatmap: tau range crop and curve normalisation
        self.normalize_chk = pn.widgets.Checkbox(
            name="Normalize each curve", value=False, margin=(4, 0, 0, 0), css_classes=["kabal-normalize-curves"]
        )
        self.tau_min_input = pn.widgets.TextInput(name="τ min (s)", value="", placeholder="auto", css_classes=["kabal-tau-min"],
                                                  sizing_mode="stretch_width", margin=0)  # fmt: skip
        self.tau_max_input = pn.widgets.TextInput(name="τ max (s)", value="", placeholder="auto", css_classes=["kabal-tau-max"],
                                                  sizing_mode="stretch_width", margin=0)  # fmt: skip
        self.tau_row = pn.Row(self.tau_min_input, self.tau_max_input, sizing_mode="stretch_width",
                              styles={"gap": "8px"}, margin=0, visible=False, css_classes=["kabal-tau-range"])  # fmt: skip
        # tracking
        self.y_sel = pn.widgets.Select(name="y axis", options=["τ", "f_c"], value="τ",
                                       sizing_mode="stretch_width", margin=0)  # fmt: skip
        self.before_chk = pn.widgets.Checkbox(
            name="Include Before cycling as cycle 0",
            value=False,
            margin=(4, 0, 0, 0),
            css_classes=["kabal-before-cycle"],
        )
        self.fade_input = pn.widgets.FloatInput(name="Fade tracks with robust share up to (%)", value=FADE_ROBUST_SHARE * 100.0, start=0.0, end=100.0, step=5.0,
                                                sizing_mode="stretch_width", margin=0)  # fmt: skip
        self.gate_input = pn.widgets.FloatInput(name="Link gate (decades)", value=LINK_GATE_DECADES, start=0.01, end=2.0, step=0.05,
                                                sizing_mode="stretch_width", margin=0)  # fmt: skip
        self.gap_input = pn.widgets.IntInput(name="Gap tolerance (spectra)", value=MAX_GAP, start=0, end=3, step=1,
                                             sizing_mode="stretch_width", margin=0)  # fmt: skip
        self.match_sel = pn.widgets.Select(
            name="Tracks",
            options=MATCH_MODES,
            value=MATCH_MODES[0],
            sizing_mode="stretch_width",
            margin=0,
            visible=compare,
        )
        self.only_dir_chk = pn.widgets.Checkbox(
            name="Rename applies to this direction only", value=False, margin=(4, 0, 0, 0), visible=not compare
        )
        self.track_box = pn.Column(
            sizing_mode="stretch_width",
            styles={"gap": "6px", "min-width": "0", **NO_SHRINK},
            margin=0,
            css_classes=["kabal-track-list"],
        )
        self.reset_names_btn = pn.widgets.Button(
            name="Reset track names", button_type="light", sizing_mode="stretch_width", margin=0, visible=not compare
        )
        self.tracks_btn = pn.widgets.FileDownload(label="Export tracks CSV", filename="tracks.csv", callback=lambda: self._payload(False),
                                                  button_type="default", sizing_mode="stretch_width", disabled=True, margin=0)  # fmt: skip
        self.tracks_zip_btn = pn.widgets.FileDownload(label="Export one CSV per track (.zip)", filename="tracks_per_track.zip",
                                                      callback=lambda: self._payload(True), button_type="default",
                                                      sizing_mode="stretch_width", disabled=True, margin=0)  # fmt: skip
        self.heatmap_btn = pn.widgets.FileDownload(label="Export heatmap CSV", filename="heatmap.zip", callback=self._heatmap_payload,
                                                   button_type="default", sizing_mode="stretch_width", disabled=True, margin=0,
                                                   css_classes=["kabal-export-heatmap"])  # fmt: skip
        self._stem = "kabal"

        head = "font-size:13px; font-weight:600; color:#1c1d1f;"
        self.section_cascade = pn.Column(
            self.offset_input,
            self.normalize_chk,
            sizing_mode="stretch_width",
            styles={"gap": "8px", "min-width": "0", **NO_SHRINK},
            margin=0,
            visible=False,
        )
        self.section_heatmap = pn.Column(
            self.x_sel, self.true_spacing_chk, self.color_sel, self.normalize_spec_chk, self.scale_note, self.heatmap_btn,
            sizing_mode="stretch_width", styles={"gap": "8px", "min-width": "0", **NO_SHRINK}, margin=0, visible=False,
        )  # fmt: skip
        self.section_tracking = pn.Column(
            pn.Row(self.track_x_sel, self.y_sel, sizing_mode="stretch_width", styles={"gap": "8px"}, margin=0),
            self.match_sel, self.before_chk,
            pn.Column(self.fade_input, pn.Row(self.gate_input, self.gap_input, sizing_mode="stretch_width", styles={"gap": "8px"}, margin=0), sizing_mode="stretch_width", margin=0),
            self.only_dir_chk,
            pn.pane.HTML(f"<div style='{head}'>Tracks</div>", margin=0, visible=not compare),
            self.track_box, self.reset_names_btn, self.tracks_btn, self.tracks_zip_btn,
            sizing_mode="stretch_width", styles={"gap": "8px", "min-width": "0", **NO_SHRINK}, margin=0, visible=False,
        )  # fmt: skip
        self.controls = pn.Column(self.view_sel, self.lambda_note, self.tau_row, self.section_cascade, self.section_heatmap, self.section_tracking, self.note,
                                  sizing_mode="stretch_width", styles={"gap": "8px", "min-width": "0", **NO_SHRINK}, margin=0, css_classes=["kabal-evo-controls"])  # fmt: skip

        self.view_sel.param.watch(self._view_changed, "value")
        self.reset_names_btn.on_click(lambda _e: self._reset())
        for w in (self.offset_input, self.x_sel, self.true_spacing_chk, self.color_sel, self.normalize_spec_chk, self.normalize_chk,
                  self.tau_min_input, self.tau_max_input, self.y_sel, self.before_chk, self.fade_input, self.gate_input, self.gap_input, self.match_sel, self.track_x_sel):  # fmt: skip
            w.param.watch(lambda _e: self._changed(), "value")

    # ------------------------------------------------------------------ state

    @property
    def view(self) -> str:
        return self.view_sel.value

    @property
    def is_overlay(self) -> bool:
        return self.view_sel.value == "Overlay"

    @property
    def needs_same_lambda(self) -> bool:
        return self.view_sel.value in ("Heatmap", "Peak tracking")

    def params(self) -> dict[str, Any]:
        """Tracking parameters (written into the exports)."""
        gate = float(self.gate_input.value or LINK_GATE_DECADES)
        gap = int(self.gap_input.value if self.gap_input.value is not None else MAX_GAP)
        fade = float(self.fade_input.value if self.fade_input.value is not None else FADE_ROBUST_SHARE * 100.0) / 100.0
        return {"gate": gate, "max_gap": gap, "fade_share": fade, "include_before": bool(self.before_chk.value)}

    def _changed(self) -> None:
        if not self._suspend:
            self._on_change()

    def _view_changed(self, _event: Any) -> None:
        v = self.view_sel.value
        self.section_cascade.visible = v == "Cascade"
        self.section_heatmap.visible = v == "Heatmap"
        self.section_tracking.visible = v == "Peak tracking"
        self.tau_row.visible = v in ("Cascade", "Heatmap")
        self.lambda_note.visible = self.needs_same_lambda
        self._changed()

    # ------------------------------------------------------------------ figure

    def figure(
        self,
        groups: list[EvoGroup],
        names_for: Callable[[str], list[TrackName]],
        *,
        show_peaks: bool,
        show_grid: bool,
        uirevision: Any,
    ) -> go.Figure:
        """Figure of the chosen non-overlay view for the given groups (also updates the note and the track list)."""
        v = self.view
        self.last_gts = []
        self.last_heatmap = []
        note = ""
        tau_min, tau_max, tau_msg = parse_tau_range(self.tau_min_input.value, self.tau_max_input.value)
        if v == "Cascade":
            norm = bool(self.normalize_chk.value)
            fig = build_cascade_figure(
                groups,
                self.offset_input.value,
                show_peaks,
                show_grid,
                uirevision,
                norm,
                tau_min,
                tau_max,
                self.plot_width_px,
            )
            step = cascade_step(groups, self.offset_input.value, norm, tau_min, tau_max)
            if norm:
                note = f"Spectra in time order, earliest at the bottom. Each curve divided by its own maximum; offset {step:.3g} per spectrum."
            else:
                note = f"Spectra in time order, earliest at the bottom. Offset {step:.3g} Ω per spectrum (near-measurement-limit ends not counted)."
            note = _esc(note + (" " + tau_msg if tau_msg else ""))
        elif v == "Heatmap":
            true_sp = bool(self.true_spacing_chk.value)
            fig = build_heatmap_figure(
                groups, x_mode=self.x_sel.value, true_spacing=true_sp, color_scale=self.color_sel.value,
                normalize=bool(self.normalize_spec_chk.value), tau_min=tau_min, tau_max=tau_max,
                show_peaks=show_peaks, show_grid=show_grid, uirevision=uirevision, collect=self.last_heatmap, plot_width_px=self.plot_width_px,
            )  # fmt: skip
            meta = fig.layout.meta or {}
            fb = list(meta.get("ordinal_fallback") or []) if true_sp else []
            note = HEATMAP_NOTE + ("" if true_sp and not fb else ORDINAL_NOTE)
            if fb:
                note += f" True spacing needs distinct {self.x_sel.value} values: the {', '.join(fb)} panel is drawn by order."
            if meta.get("clip_note"):
                note += f" Colour scale: {self.color_sel.value}; {meta['clip_note']}."
            note = _esc(note + (" " + tau_msg if tau_msg else ""))
        elif v == "Peak tracking":
            fig, note = self._tracking_figure(groups, names_for, show_grid, uirevision)
        else:
            fig = message_figure("")
        _safe_execute(lambda: setattr(self.note, "object", note))
        return fig

    def _tracking_figure(
        self, groups: list[EvoGroup], names_for: Callable[[str], list[TrackName]], show_grid: bool, uirevision: Any
    ):
        p = self.params()
        gts: list[GroupTracks] = []
        for g in groups:
            gt = GroupTracks(g)
            names = names_for(g.experiment_id)
            for d, (series, tracks) in track_series(g.spectra, p["include_before"], p["gate"], p["max_gap"]).items():
                gt.by_direction[d] = (series, tracks, assign_names(tracks, d, names))
            gts.append(gt)
        self.last_gts = gts
        self.last_params = p
        enough = any(len(series) >= 2 for gt in gts for (series, _t, _a) in gt.by_direction.values())
        if not enough:
            self._fill_track_rows()
            return message_figure(
                "Peak tracking needs the DRT of at least two spectra of one direction (After discharge N or After charge N)."
            ), _esc("Show at least two spectra of one direction.")
        n_tracks = sum(len(t) for gt in gts for (_s, t, _a) in gt.by_direction.values())
        n_faded = sum(
            1 for gt in gts for (_s, tracks, _a) in gt.by_direction.values() for t in tracks if t.faded(p["fade_share"])
        )
        note = (
            f"{n_tracks} tracks ({n_faded} faded: one spectrum only, or robust share up to {p['fade_share'] * 100:g} %). "
            f"Peaks are linked by τ proximity (±{p['gate']:g} decade, gap tolerance {p['max_gap']}); filled marker = robust peak, "
            "hollow = not robust, ! = near the measurement limit. No physical meaning is attached to a track."
        )
        if self.compare and self.match_sel.value == MATCH_MODES[0]:
            fig, unnamed = build_tracking_by_name_figure(
                gts, self.y_sel.value, self.track_x_sel.value, show_grid, uirevision
            )
            if unnamed:
                note += (
                    f" {unnamed} unnamed tracks are not matched across experiments — name them in the Experiment view."
                )
        else:
            fig = build_tracking_figure(
                gts, self.y_sel.value, self.track_x_sel.value, p["fade_share"], show_grid, uirevision
            )
        self._fill_track_rows()
        return fig, _esc(note)

    # ------------------------------------------------------------------ track list (Experiment view) and exports

    def set_rename_handler(self, handler: Callable[[str, str, Track, TrackName | None, str, bool], None]) -> None:
        """``handler(experiment_id, direction, track, current_band, new_name, only_this_direction)``."""
        self._rename = handler

    def set_reset_handler(self, handler: Callable[[], None]) -> None:
        self._reset_handler = handler

    def _reset(self) -> None:
        if self._reset_handler:
            self._reset_handler()

    def _fill_track_rows(self) -> None:
        """One text input per track (Experiment view): the label tells where the track lives, the value is its name."""
        if self.compare:
            return
        rows: list[Any] = []
        p = self.last_params
        for gt in self.last_gts:
            for d in DIRECTIONS:
                series, tracks, assigned = gt.by_direction.get(d, ([], [], {}))
                for t in tracks:
                    lo, hi = t.tau_range
                    pos = t.positions
                    first, last = t.members[pos[0]].r_peak_Ohm, t.members[pos[-1]].r_peak_Ohm
                    faded = t.faded(p.get("fade_share", FADE_ROBUST_SHARE))
                    tags = (
                        ("faded" if faded else "")
                        + (", " if faded and t.near_limit else "")
                        + ("! near limit" if t.near_limit else "")
                    )
                    label = (
                        f"{d.capitalize()} T{t.track_id} · {t.n}/{len(series)} spectra · τ {lo:.2g}–{hi:.2g} s · "
                        f"R {first:.3g}→{last:.3g} Ω · robust {t.robust_share * 100:.0f} %"
                        + (f" · {tags}" if tags else "")
                    )
                    band = assigned.get(t.track_id)
                    ti = pn.widgets.TextInput(
                        name=label, value=band.name if band else "", placeholder=f"T{t.track_id}",
                        sizing_mode="stretch_width", margin=0, css_classes=["kabal-track-name"],
                        styles={"opacity": "0.55"} if faded else {}, stylesheets=[TRACK_LABEL_CSS],
                    )  # fmt: skip
                    ti.param.watch(self._make_watcher(gt.group.experiment_id, d, t, band), "value")
                    rows.append(ti)
        _safe_execute(lambda: setattr(self.track_box, "objects", rows))

    def _make_watcher(self, eid: str, direction: str, track: Track, band: TrackName | None):
        def _w(event: Any) -> None:
            handler = getattr(self, "_rename", None)
            if handler is None or event.new == (band.name if band else ""):
                return
            handler(eid, direction, track, band, str(event.new or ""), bool(self.only_dir_chk.value))

        return _w

    def update_exports(self, stem: str) -> None:
        """Enable the track export buttons when tracks exist."""
        self._stem = stem
        ok = bool(self.last_gts) and any(
            tracks for gt in self.last_gts for (_s, tracks, _a) in gt.by_direction.values()
        )

        def _ui() -> None:
            self.tracks_btn.disabled = self.tracks_zip_btn.disabled = not ok
            self.heatmap_btn.disabled = not self.last_heatmap
            self.heatmap_btn.filename = f"{stem}_heatmap.zip"
            self.tracks_btn.filename = f"{stem}_tracks.csv" if len(self.last_gts) <= 1 else f"{stem}_tracks.zip"
            self.tracks_zip_btn.filename = f"{stem}_tracks_per_track.zip"

        _safe_execute(_ui)

    def _payload(self, per_track: bool) -> io.BytesIO:
        if not self.last_gts:
            raise ValueError("Nothing to export: open the Peak tracking view with computed DRT first.")
        _name, data = build_tracks_export(self.last_gts, self.last_params, per_track, self._stem)
        return io.BytesIO(data)

    def _heatmap_payload(self) -> io.BytesIO:
        if not self.last_heatmap:
            raise ValueError("Nothing to export: open the Heatmap view with computed DRT first.")
        _name, data = build_heatmap_export(self.last_heatmap, self._stem)
        return io.BytesIO(data)

    def display_names(self) -> dict[str, list[str]]:
        """``{direction: [display name of each track]}`` of the first group (for tests)."""
        out: dict[str, list[str]] = {}
        if not self.last_gts:
            return out
        for d, (_s, tracks, assigned) in self.last_gts[0].by_direction.items():
            out[d] = [display_name(t, assigned) for t in tracks]
        return out
