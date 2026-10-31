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

from kabal.core.xrd.evolution import state_of
from kabal.core.xrd.processing import ProcessingParams
from kabal.storage.xrd import XrdScan
from kabal.ui import xrd_render as xr
from kabal.ui.add_to_dashboard import StarButton
from kabal.ui.expanded_panel import ExpandedChrome
from kabal.ui.style import ANALYZE_CSS, CARD_CONTAINER, CARD_HEIGHT_PX
from kabal.ui.xrd_view import XrdContext, XrdScanView
from kabal.ui.xrd_widgets import active_processing_line, cycle_input, mark_amber, state_dropdown

logger = logging.getLogger(__name__)

ALL_SCANS = "__all__"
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
        self.title = pn.pane.HTML(
            "<h2 style='margin:0; font-size:17px; font-weight:600; color:#1c1d1f; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;' "
            "title='X-ray diffraction (XRD)'>X-ray diffraction (XRD)</h2>",
            align="center", margin=0, css_classes=["kabal-plot-card-title", "kabal-xrd-card-title"],
            styles={"min-width": "0", "flex": "1 1 auto", "overflow": "hidden"},
        )  # fmt: skip
        self.scan_select = pn.widgets.Select(
            name="", options={}, width=250, margin=(0, 6, 0, 0), css_classes=["kabal-xrd-card-scan"], visible=False
        )
        self.scan_select.param.watch(self._card_scan_changed, "value")
        self.card_star = StarButton(self._card_spec, ctx.get_hooks)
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
        self.card_plot = pn.pane.Plotly(
            None, sizing_mode="stretch_both", margin=0, css_classes=["kabal-xrd-card-plot"],
            config={"responsive": True, "scrollZoom": False, "displayModeBar": "hover", "displaylogo": False},
        )  # fmt: skip
        #: one row per scan: name, potential and the segmented control of its electrochemical state (▲ ▼ ■ ?)
        self.scan_list = pn.Column(
            sizing_mode="stretch_width", margin=(4, 0, 0, 0), css_classes=["kabal-xrd-scan-list"],
            styles={"gap": "2px"},
        )  # fmt: skip
        #: the plot and the scan list in one box with an explicit height (the card does not count stacked children by itself)
        #: the plot fills the card between the header and the footer; the scan list (state, cycle) and the scan selector live in the workspace
        self.plot_box = pn.Column(
            self.card_plot, sizing_mode="stretch_both", margin=0, styles={"flex": "1 1 0", "min-height": "0", "width": "100%", "overflow": "hidden"}
        )
        header = pn.Row(
            self.title, pn.Spacer(sizing_mode="stretch_width", min_width=0), self.card_star.widget, self.expand_btn,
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
        #: the state and cycle of every scan (they moved here from the card, which only shows the plot)
        self.ws_state_box = pn.Column(
            pn.pane.HTML("<div style='font-size:12px; font-weight:600; color:#5b5e64; margin-bottom:4px;'>Scans: state and cycle</div>", margin=0),
            self.scan_list, sizing_mode="stretch_width", margin=(0, 0, 8, 0), css_classes=["kabal-xrd-ws-state-box"],
            styles={"background": "#f8fafc", "border": "1px solid #e8edf3", "border-radius": "10px", "padding": "8px 12px"},
        )  # fmt: skip
        # the dashboard star sits at the top right of the workspace title (same component everywhere), not in the side panel's Close row
        self.chrome.action_row.remove(self.scan_view.star.widget)
        side = self.chrome.build(*self.scan_view.side_cards, self.bridge, extra_css=["kabal-xrd-ws-side"])
        main = pn.Column(
            self.ws_scan_box, self.ws_state_box, self.scan_view.main, sizing_mode="stretch_both", margin=0, css_classes=["kabal-xrd-ws-main"],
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
        self._rebuild_scan_list()
        if scans:
            self.render_card()
        else:
            self.card_plot.object = None
            self.info.object = ""
        self.card_star.refresh()
        return bool(scans)

    def _rebuild_scan_list(self) -> None:
        """One line per scan: name, potential, and a small state dropdown + cycle (stored at once; the phase evolution reads them).

        A scan whose state is unknown, or was read from the file name and not confirmed yet, is amber."""
        rows = []
        for s in self.scans:
            e = f"E = {s.potential_V:.3f} V" if s.potential_V is not None else "E = —"
            label = pn.pane.HTML(
                f"<div style='font-size:12.5px; line-height:28px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;' "
                f"title='{html.escape(s.name, quote=True)}'>{html.escape(s.name)} · {e}</div>",
                sizing_mode="stretch_width", margin=(0, 0, 0, 0), min_width=60,
            )  # fmt: skip
            state = state_of(s.meta)
            flags = s.meta.get("filename_tokens") or {}
            pending = {k for k in ("state", "cycle") if isinstance(flags.get(k), dict) and not flags[k].get("confirmed", True)}
            dd = state_dropdown(
                state, lambda st, sid=s.scan_id: self._state_picked(sid, st), css="kabal-xrd-card-state", width=112
            )
            dd.description = (
                "State not given in the file name: choose it (amber until you do)" if state == "unknown"
                else "State read from the file name: change it or leave it to confirm" if "state" in pending else "Electrochemical state of the sample"
            )  # fmt: skip
            mark_amber(dd, state == "unknown" or "state" in pending)
            cyc = cycle_input(s.cycle, lambda c, sid=s.scan_id: self._cycle_picked(sid, c), css="kabal-xrd-card-cycle", width=58)
            cyc.description = "Cycle (1 = first)"
            mark_amber(cyc, "cycle" in pending)
            rows.append(pn.Row(label, dd, cyc, sizing_mode="stretch_width", margin=0, styles={"align-items": "center"}))
        self.scan_list.objects = rows
        self.scan_list.visible = bool(rows)
        self.scan_list.height = 34 * len(rows) + 4  # one line per scan
        self.ws_state_box.visible = bool(rows)

    def _state_picked(self, scan_id: str, state: str) -> None:
        svc = self.svc
        if svc is None:
            return
        try:
            svc.store.set_scan_state([scan_id], state)
        except Exception as exc:
            logger.exception("Could not set the state of scan %s", scan_id)
            self.ctx.notify("error", f"Could not set the state: {exc}")
            return
        self.ctx.library_changed()

    def _cycle_picked(self, scan_id: str, cycle: int) -> None:
        svc = self.svc
        if svc is None:
            return
        try:
            svc.store.set_scan_cycle([scan_id], cycle)
        except Exception as exc:
            logger.exception("Could not set the cycle of scan %s", scan_id)
            self.ctx.notify("error", f"Could not set the cycle: {exc}")
            return
        self.ctx.library_changed()

    def _card_scan_changed(self, event: Any) -> None:
        if self._loading:
            return
        self.current = event.new
        self.render_card()
        self.card_star.refresh()

    def _scan_ids(self) -> list[str]:
        return [s.scan_id for s in self.scans] if self.current == ALL_SCANS else [self.current]

    def render_card(self) -> None:
        svc = self.svc
        if svc is None or not self.scans:
            return
        ids = self._scan_ids()
        try:
            if len(ids) == 1:
                scan = svc.store.require_scan(ids[0])
                out = xr.figure_pattern(
                    svc,
                    ids[0],
                    scan.processing,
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
                out = xr.figure_cascade(svc, ids, ProcessingParams(normalise="max"), "2theta", None, None, False)
            out.figure.update_layout(height=None, autosize=True)
            if len(ids) > 1:
                # the cascade keeps 190 px at the right for its trace labels; in the card they sit inside the plot at the right edge
                # (shortened, the full name is in the hover) so the pattern uses the card's width
                out.figure.update_layout(margin={"r": 20})
                for a in out.figure.layout.annotations:
                    if a.xref == "paper" and a.x is not None and a.x > 1:
                        a.update(x=0.995, xanchor="right", yanchor="bottom", text=a.text if len(a.text) <= 14 else a.text[:13] + "…")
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
            bits.append(f"{len(ids)} scans, normalised to the maximum")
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
                scan = svc.store.require_scan(ids[0])
                return xr.make_spec(svc, "xrd_pattern", ids, scan.processing, {}, with_provenance=with_provenance)
            return xr.make_spec(
                svc, "xrd_cascade", ids, ProcessingParams(normalise="max"), {}, with_provenance=with_provenance
            )
        except ValueError as exc:
            raise SpecCaptureError(str(exc)) from exc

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
