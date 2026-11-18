"""XRD as one more technique of an experiment (or of a sample-only entry): the Experiment view's XRD card and its workspace (Phase 11b).

* The **card** appears in the Experiment view only when the experiment has XRD scans. It shows a compact pattern like the EIS card
  (one scan, or all scans as a cascade), a ☆ and ⤢ Analyze.
* The **workspace** is the full-screen overlay opened by Expand. It is built from the shared expanded-panel component
  (``ExpandedChrome``: Close / ☆ / the Update panel box of a dashboard edit) and shows the scan view: the tabs
  **Pattern | Processing | Peaks | Phases**, the window navigator (10° default, ◀ ▶) and the axis 2θ / d / Q.

The view that hosts the section supplies the overlay (``show_overlay`` / ``on_close``); this module never knows about the app.
"""

from __future__ import annotations

import html
import logging
from collections.abc import Callable
from typing import Any

import panel as pn

from kabal.core.xrd.geometry import DEFAULT_WAVELENGTH_A, window_from_q, window_to_q
from kabal.core.xrd.processing import ProcessingParams
from kabal.storage.xrd import XrdScan, XrdStoreError
from kabal.ui import xrd_render as xr
from kabal.ui.add_to_dashboard import StarButton
from kabal.ui.app_style import StyledPlotly
from kabal.ui.expanded_panel import ExpandedChrome
from kabal.ui.style import ANALYZE_CSS, CARD_CONTAINER, CARD_HEIGHT_PX, COMPACT_CARD_MAX_PX
from kabal.ui.xrd_reference_peak import NORM_TIP
from kabal.ui.xrd_view import XrdContext, XrdScanView
from kabal.ui.xrd_widgets import active_processing_line

logger = logging.getLogger(__name__)

ALL_SCANS = "__all__"
CARD_NORM_TIP = NORM_TIP
CARD_HEIGHT = 330
CARD_STYLES = {
    "flex-direction": "column", "background": "#ffffff", "border": "1px solid #e3e1dc", "border-radius": "12px",
    "padding": "8px 12px 10px 12px", "box-sizing": "border-box", "overflow": "hidden", "height": f"{CARD_HEIGHT_PX}px", "min-height": f"{CARD_HEIGHT_PX}px", "max-height": f"{CARD_HEIGHT_PX}px", "min-width": "0", "flex-shrink": "0",
    "container-type": "inline-size", "container-name": CARD_CONTAINER,
}  # fmt: skip


def _bridge() -> Any:
    """Own Esc bridge of the workspace (a ReactiveHTML model must live in exactly one layout)."""
    from kabal.ui.experiment_view import ExpandBridge

    return ExpandBridge()


class XrdSection:
    """The XRD card + workspace of one experiment, or of a sample-only scan."""

    def __init__(
        self,
        ctx: XrdContext,
        get_edit_hooks: Callable[[], Any],
        show_overlay: Callable[[Any], None],
        on_close: Callable[[], None],
        card_width: str = "half",
    ) -> None:
        self.ctx = ctx
        self._show_overlay = show_overlay
        self._on_close = on_close
        self.experiment_id: str | None = None
        self.scans: list[XrdScan] = []
        self.current: str = ALL_SCANS  # scan id shown on the card, or ALL_SCANS
        self.is_open = False
        self._loading = False

        # ---- card
        # in a narrow card (two cards per row on a small screen) the title is "XRD" so the normalisation selector, ☆ and ⤢ keep their
        # place; the full name stays in the tooltip
        self.title = pn.pane.HTML(
            "<h2 style='margin:0; font-size:17px; font-weight:600; color:#1c1d1f; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;' "
            "title='X-ray diffraction (XRD)'><span class='t-long'>X-ray diffraction (XRD)</span><span class='t-short'>XRD</span></h2>",
            stylesheets=[
                (
                    f".t-short {{ display: none; }} @container {CARD_CONTAINER} (max-width: {COMPACT_CARD_MAX_PX}px) "
                    "{ .t-long { display: none; } .t-short { display: inline; } }"
                ),
            ],
            align="center", margin=0, css_classes=["kabal-plot-card-title", "kabal-xrd-card-title"],
            styles={"min-width": "0", "flex": "1 1 auto", "overflow": "hidden"},
        )  # fmt: skip
        self.scan_select = pn.widgets.Select(
            name="", options={}, width=250, margin=(0, 6, 0, 0), css_classes=["kabal-xrd-card-scan"], visible=False
        )
        self.scan_select.param.watch(self._card_scan_changed, "value")
        #: the same choice as "Normalise patterns to" in Compare (default Maximum); the ☆ panel stores it
        self.norm_select = pn.widgets.Select(
            name="", options=xr.NORMALISE_CHOICES, value="max", width=150, margin=0, align="center",
            description=CARD_NORM_TIP,
            css_classes=["kabal-xrd-card-norm"],
        )  # fmt: skip
        self.norm_select.param.watch(self._card_norm_changed, "value")
        #: the window of "Reference peak (area)": the project's setting (also edited in Compare); shown only for that choice
        self.ref_lo = pn.widgets.FloatInput(
            name="", placeholder="from °", width=70, margin=0, align="center", start=0.0, end=180.0, step=0.1, visible=False,
            description="Reference peak window, from (° 2θ)", css_classes=["kabal-xrd-card-ref-lo"],
        )  # fmt: skip
        self.ref_hi = pn.widgets.FloatInput(
            name="", placeholder="to °", width=70, margin=0, align="center", start=0.0, end=180.0, step=0.1, visible=False,
            description="Reference peak window, to (° 2θ)", css_classes=["kabal-xrd-card-ref-hi"],
        )  # fmt: skip
        self.ref_lo.param.watch(self._card_ref_changed, "value")
        self.ref_hi.param.watch(self._card_ref_changed, "value")
        self.card_star = StarButton(self._card_spec, ctx.get_hooks)
        self.card_star.with_export(lambda: self.card_plot, "XRD pattern")
        self.expand_btn = pn.widgets.Button(
            name="⤢ Analyze", button_type="default", css_classes=["kabal-expand-btn", "kabal-xrd-expand"], stylesheets=[ANALYZE_CSS],
            description="Analyze: open the XRD workspace with all the settings",
            align="center", margin=0,
        )  # fmt: skip
        self.expand_btn.on_click(lambda _e: self.open_workspace())
        self.info = pn.pane.HTML(
            "", margin=(4, 0, 0, 0), css_classes=["kabal-xrd-card-info", "kabal-card-footer"], sizing_mode="stretch_width",
            styles={"flex": "0 0 auto", "min-height": "40px"},
        )
        self.card_plot = StyledPlotly(
            None, style_group="experiment", style_kind="xrd_pattern", style_label="XRD pattern", sizing_mode="stretch_both", margin=0, css_classes=["kabal-xrd-card-plot"],
            config={"responsive": True, "scrollZoom": False, "displayModeBar": "hover", "displaylogo": False},
        )  # fmt: skip
        #: the plot in one box with an explicit height (the card does not count stacked children by itself)
        #: the plot fills the card between the header and the footer; the scan selector lives in the workspace, state and cycle are chips of the scan
        self.plot_box = pn.Column(
            self.card_plot, sizing_mode="stretch_both", margin=0, styles={"flex": "1 1 0", "min-height": "0", "width": "100%", "overflow": "hidden"}
        )
        header = pn.Row(
            self.title, pn.Spacer(sizing_mode="stretch_width", min_width=0), self.norm_select, self.ref_lo, self.ref_hi, self.card_star.widget, self.card_star.export.widget, self.expand_btn,
            sizing_mode="stretch_width", margin=(0, 0, 8, 0), css_classes=["kabal-plot-card-header"],
            styles={"align-items": "center", "gap": "8px", "flex-wrap": "nowrap", "min-width": "0", "min-height": "36px", "flex": "0 0 auto"},
        )  # fmt: skip
        self.card = pn.Column(
            header, self.plot_box, self.info,
            sizing_mode="stretch_width", css_classes=["kabal-xrd-card"], visible=False, margin=0, styles=dict(CARD_STYLES),
        )  # fmt: skip
        self.set_card_width(card_width)

        # ---- workspace
        self.scan_view = XrdScanView(ctx)
        self.chrome = ExpandedChrome(
            on_close=on_close, star=self.scan_view.star, get_edit_hooks=get_edit_hooks, title="XRD workspace"
        )
        self.bridge = _bridge()
        self.bridge.param.watch(lambda _e: self._on_close(), "close_trigger")
        # B1: the scan selector sits at the top of the workspace (when the experiment has several scans); every tab works on that scan
        self.ws_scan = pn.widgets.Select(
            name="Scan", options={}, sizing_mode="stretch_width", margin=0, css_classes=["kabal-xrd-ws-scan"]
        )
        self.ws_scan.param.watch(self._ws_scan_changed, "value")
        self.ws_scan_box = pn.Column(
            self.ws_scan, sizing_mode="stretch_width", margin=(0, 0, 8, 0), css_classes=["kabal-xrd-ws-scan-box"],
            styles={"background": "#f8fafc", "border": "1px solid #e8edf3", "border-radius": "10px", "padding": "8px 12px"},
        )  # fmt: skip
        # the dashboard star sits at the top right of the workspace title (same component everywhere), not in the side panel's Close row
        self.chrome.action_row.remove(self.scan_view.star.widget)
        side = self.chrome.build(*self.scan_view.side_cards, self.bridge, extra_css=["kabal-xrd-ws-side"])
        main = pn.Column(
            self.ws_scan_box, self.scan_view.main, sizing_mode="stretch_both", margin=0, css_classes=["kabal-xrd-ws-main"],
            styles={"flex": "1 1 auto", "min-width": "0", "height": "100%", "overflow-y": "auto", "overflow-x": "hidden", "padding": "4px 8px"},
        )  # fmt: skip
        self.side_panel = side
        self.layout = pn.Row(
            side, main, sizing_mode="stretch_both", margin=0, css_classes=["kabal-xrd-workspace"],
            styles={"display": "flex", "flex-direction": "row", "gap": "20px", "width": "100%", "height": "100%", "min-width": "0"},
        )  # fmt: skip

    # ------------------------------------------------------------------------------------------------------------ card

    def set_card_width(self, mode: str) -> None:
        """``half`` = beside the other cards of the grid, ``full`` = the only card of a sample-only entry."""
        if mode == "full":
            self.card.styles = {**CARD_STYLES, "flex": "1 1 auto", "width": "100%", "max-width": "1000px"}
        else:
            self.card.styles = {
                **CARD_STYLES,
                "flex": "0 0 calc(50% - 7px)",
                "width": "calc(50% - 7px)",
                "max-width": "calc(50% - 7px)",
            }

    @property
    def svc(self) -> Any:
        return self.ctx.get_service()

    def set_experiment(self, experiment_id: str | None) -> bool:
        """Load the scans linked to an experiment; the card is shown only when there are some. Returns whether it is shown."""
        self.experiment_id = experiment_id
        svc = self.svc
        scans = svc.store.list_scans(experiment_id=experiment_id) if (svc and experiment_id) else []
        return self._set_scans(scans)

    def set_scan(self, scan_id: str) -> bool:
        """A sample-only entry: the card of that one scan."""
        self.experiment_id = None
        svc = self.svc
        scan = svc.store.get_scan(scan_id) if svc else None
        return self._set_scans([scan] if scan else [], keep_current=scan_id)

    def _set_scans(self, scans: list[XrdScan], keep_current: str | None = None) -> bool:
        self.scans = scans
        self._loading = True
        try:
            opts = {f"{s.name} · {s.scan_id}": s.scan_id for s in scans}
            self.scan_select.options = ({"All scans (cascade)": ALL_SCANS} if len(scans) > 1 else {}) | opts
            ids = [s.scan_id for s in scans]
            self.current = (
                keep_current
                if keep_current in ids
                else (
                    self.current
                    if self.current in ids
                    else (ALL_SCANS if len(scans) > 1 else (ids[0] if ids else ALL_SCANS))
                )
            )
            if len(scans) <= 1 and ids:
                self.current = ids[0]
            self.scan_select.value = self.current
            self.scan_select.visible = len(scans) > 1
            self.ws_scan.options = opts
            if ids:
                self.ws_scan.value = self.current if self.current in ids else ids[0]
            self.ws_scan_box.visible = len(scans) > 1
        finally:
            self._loading = False
        self.card.visible = bool(scans)
        if scans:
            self.render_card()
        else:
            self.card_plot.object = None
            self.info.object = ""
        self.card_star.refresh()
        return bool(scans)

    def _card_scan_changed(self, event: Any) -> None:
        if self._loading:
            return
        self.current = event.new
        self.render_card()
        self.card_star.refresh()

    def _card_norm_changed(self, _event: Any) -> None:
        if self._loading:
            return
        self._sync_ref_inputs()
        self.render_card()
        self.card_star.refresh()

    def _sync_ref_inputs(self) -> None:
        """Show the reference-peak window inputs for "Reference peak (area)", filled from the project setting."""
        on = self.norm_select.value == "ref_area"
        if on and self.svc is not None and self.ref_lo.value is None and self.ref_hi.value is None:
            q = self.svc.store.reference_window_q()
            win = window_from_q(q[0], q[1], "2theta", self._wavelength_A()) if q else None
            if win:
                self._loading, was = True, self._loading
                try:
                    self.ref_lo.value, self.ref_hi.value = (round(win[0], 3), round(win[1], 3))
                finally:
                    self._loading = was
        self.ref_lo.visible = self.ref_hi.visible = on

    def _card_ref_changed(self, _event: Any) -> None:
        if self._loading:
            return
        lo, hi = self.ref_lo.value, self.ref_hi.value
        if self.svc is not None and lo is not None and hi is not None:
            try:
                q = window_to_q(float(lo), float(hi), "2theta", self._wavelength_A())  # stored in Q: the radiation does not matter
                self.svc.store.set_reference_window_q(*q)
            except (XrdStoreError, ValueError) as exc:
                self.ctx.notify("error", str(exc))
                return
        self.render_card()
        self.card_star.refresh()

    def _card_window_dragged(self, event: Any) -> None:
        """A window dragged on the card's pattern becomes the reference-peak window (stored like a typed one)."""
        from kabal.ui import window_drag

        if self.norm_select.value != "ref_area":
            return
        rng = window_drag.dragged_range(event.new)
        if rng is None:
            return
        self._loading, was = True, self._loading
        try:
            self.ref_lo.value, self.ref_hi.value = round(rng[0], 2), round(rng[1], 2)
        finally:
            self._loading = was
        self._card_ref_changed(None)

    def _wavelength_A(self) -> float:
        """The wavelength that converts the card's typed 2θ window: the first scan of the card with one, else Cu Kα1."""
        shown = set(self._scan_ids())
        for s in self.scans:
            if s.scan_id in shown and s.has_wavelength and s.wavelength.ka1:
                return float(s.wavelength.ka1)
        return DEFAULT_WAVELENGTH_A

    def _norm_args(self) -> tuple[str, tuple[float, float] | None, str | None]:
        """``(normalise, window in Q, note)``: "Reference peak (area)" without a valid window falls back to each scan's own processing.
        The window is typed in degrees 2θ and kept in Q (Å⁻¹); each scan converts it with its own wavelength."""
        norm = self.norm_select.value
        if norm != "ref_area":
            return norm, None, None
        lo, hi = self.ref_lo.value, self.ref_hi.value
        if lo is not None and hi is not None and hi > lo:
            try:
                return norm, window_to_q(float(lo), float(hi), "2theta", self._wavelength_A()), None
            except ValueError:
                pass
        return "scan", None, "Reference peak (area): enter the from / to 2θ of the reference reflection next to the selector."

    def _single_processing(self, scan_id: str) -> ProcessingParams:
        """The processing of the one-scan card: the scan's own, with the card's normalisation unless "As processed"."""
        norm, win, _note = self._norm_args()
        return xr.scan_selection(self.svc, [scan_id], None, ProcessingParams(), None, norm, from_stored=True, norm_window_q=win)[scan_id]

    def _scan_ids(self) -> list[str]:
        return [s.scan_id for s in self.scans] if self.current == ALL_SCANS else [self.current]

    def render_card(self) -> None:
        svc = self.svc
        if svc is None or not self.scans:
            return
        ids = self._scan_ids()
        xr.set_cps_availability(self.norm_select, svc, ids, CARD_NORM_TIP)
        try:
            if len(ids) == 1:
                out = xr.figure_pattern(
                    svc,
                    ids[0],
                    self._single_processing(ids[0]),
                    "2theta",
                    None,
                    False,
                    False,
                    xr.DEFAULT_PEAK_PROMINENCE,
                    xr.DEFAULT_PEAK_MIN_DISTANCE,
                    [],
                    False,
                    False,
                )
            else:
                out = xr.figure_cascade(svc, ids, self._cascade_selection(ids), "2theta", None, None, False)
            out.figure.update_layout(height=None, autosize=True)
            if len(ids) > 1:
                # the cascade keeps 190 px at the right for its trace labels; in the card they sit inside the plot at the right edge
                # (shortened, the full name is in the hover) so the pattern uses the card's width
                out.figure.update_layout(margin={"r": 20})
                for a in out.figure.layout.annotations:
                    if a.xref == "paper" and a.x is not None and a.x > 1:
                        a.update(x=0.995, xanchor="right", yanchor="bottom", text=a.text if len(a.text) <= 14 else a.text[:13] + "…")
            _norm, win, ref_note = self._norm_args()
            if self.norm_select.value == "ref_area":
                from kabal.ui import window_drag

                if window_drag.make_draggable(out.figure) and not getattr(self, "_drag_watched", False):
                    self.card_plot.param.watch(self._card_window_dragged, "selected_data")  # drag a window = the reference peak
                    self._drag_watched = True
            if win is not None:
                from kabal.ui.xrd_reference_peak import checks, decorate

                decorate(out.figure, window_from_q(win[0], win[1], "2theta", self._wavelength_A()))
                out.notes.extend(checks(svc, ids, self._cascade_selection(ids), win) if len(ids) > 1 else [])
            if ref_note:
                out.notes.insert(0, ref_note)
            self.card_plot.object = out.figure
            self.info.object = self._info_html(ids, out.notes)
        except Exception as exc:
            logger.exception("Could not draw the XRD card")
            self.ctx.notify("error", f"Could not draw the XRD pattern: {exc}")

    def _info_html(self, ids: list[str], notes: list[str]) -> str:
        svc = self.svc
        bits = []
        if len(ids) == 1:
            s = svc.store.require_scan(ids[0])
            wl = s.wavelength
            bits.append(s.scan_type)
            bits.append(
                f"{wl.radiation} Kα1 {wl.ka1:.4f} Å"
                if wl.known and wl.ka1 is not None
                else "<span style='color:#b91c1c;'>no wavelength (2θ only)</span>"
            )
            if s.potential_V is not None:
                bits.append(
                    f"E = {s.potential_V:.3f} V"
                    + (" (filename, unconfirmed)" if s.potential_source == "filename" else "")
                )
        else:
            label = next(k for k, v in xr.NORMALISE_CHOICES.items() if v == self.norm_select.value)
            bits.append(f"{len(ids)} scans, normalised to: {label}")
        extra = "".join(f"<div style='color:#9a3412;'>{html.escape(n)}</div>" for n in notes[:1])
        body = " · ".join(b if b.startswith("<span") else html.escape(b) for b in bits)
        active = (
            active_processing_line(svc.store.require_scan(ids[0]).processing) if len(ids) == 1 else f"Active: {len(ids)} scans, each with its own processing"
        )
        return (
            f"<div class='kabal-card-active' style='font-size:12px; color:#5b5e64;'>{html.escape(active)}</div>"
            f"<div style='font-size:12px; color:#5b5e64;'>{body}</div><div style='font-size:12px;'>{extra}</div>"
        )

    def _card_spec(self, with_provenance: bool) -> Any:
        from kabal.ui.spec_capture import SpecCaptureError

        svc = self.svc
        if svc is None or not self.scans:
            raise SpecCaptureError("This experiment has no XRD scan.")
        ids = self._scan_ids()
        try:
            if len(ids) == 1:
                return xr.make_spec(
                    svc, "xrd_pattern", ids, self._single_processing(ids[0]), {}, with_provenance=with_provenance
                )
            own = {i: xr.processing_to_dict(svc.store.require_scan(i).processing) for i in ids}
            norm, win, _note = self._norm_args()
            return xr.make_spec(
                svc, "xrd_cascade", ids, ProcessingParams(), {"normalise": norm, "norm_window_q": list(win) if win else None},
                {"scan_processing": own},
                with_provenance=with_provenance,
            )  # fmt: skip
        except ValueError as exc:
            raise SpecCaptureError(str(exc)) from exc

    def _cascade_selection(self, ids: list[str]) -> dict[str, ProcessingParams]:
        """The card's cascade: each scan with its OWN active processing, put on one scale by the card's "Normalise patterns to"
        (the same rule as in Compare; "As processed in each scan" keeps each scan's own normalisation)."""
        norm, win, _note = self._norm_args()
        return xr.scan_selection(self.svc, ids, None, ProcessingParams(), None, norm, from_stored=True, norm_window_q=win)

    # ------------------------------------------------------------------------------------------------------- workspace

    def _ws_scan_changed(self, event: Any) -> None:
        if self._loading or not event.new:
            return
        self.current = event.new
        self._loading = True
        try:
            self.scan_select.value = event.new
        finally:
            self._loading = False
        self.scan_view.show_scan(event.new)

    def open_workspace(self, tab: str | None = None) -> None:
        """Show the workspace on the card's scan (the first one when the card shows all of them)."""
        if not self.scans:
            return
        sid = self.current if self.current != ALL_SCANS else self.scans[0].scan_id
        self.is_open = True
        self.bridge.active = True
        self._loading = True
        try:
            self.ws_scan.value = sid
        finally:
            self._loading = False
        if tab is not None and tab in XrdScanView.TABS:
            self.scan_view.tabs.active = XrdScanView.TABS.index(tab)
        self.scan_view.show_scan(sid)
        self._show_overlay(self.layout)
        self.scan_view.refresh_stars()

    def edit_pattern_spec(self, spec: Any) -> None:
        """Dashboard Edit of an ``xrd_pattern`` panel: open the workspace of origin on the panel's scan with the panel's settings."""
        sid = spec.experiments[0].id
        if sid in {s.scan_id for s in self.scans}:
            self.current = sid
            self._loading = True
            try:
                self.scan_select.value = sid
            finally:
                self._loading = False
        self.open_workspace()
        self.scan_view.begin_spec_edit(spec)

    def close_workspace(self) -> None:
        self.scan_view.end_spec_edit()
        self.is_open = False
        self.bridge.active = False
        self.render_card()  # the card follows what was changed in the workspace (processing, properties)
        self.card_star.refresh()

    def show_edit_box(self, text_html: str | None) -> None:
        self.chrome.show_edit_box(text_html)

    def refresh_stars(self) -> None:
        self.card_star.refresh()
        self.scan_view.refresh_stars()


__all__ = ["ALL_SCANS", "XrdSection"]
