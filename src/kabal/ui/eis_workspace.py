"""EIS workspace (Phase 9c): full-screen overlay with the tabs Nyquist | Bode | KK | DRT.

The left side panel holds the shared controls (spectrum selection, Lin-KK threshold and exclusion, area,
real size) and one section per tab. All state lives in the ``ExperimentView`` (``eis_*`` attributes, the
``KKOptionsPanel`` and the ``DRTCard``); the widgets here only display and change it, so the workspace,
the normal card and every tab always agree. Esc closes the workspace (same bridge as the other Expands).
"""

from __future__ import annotations

from typing import Any

import panel as pn

from kabal.core.analysis.eis_select import FILTERS, SpectrumFilter, filter_spectra, match_text
from kabal.ui.add_to_dashboard import StarButton
from kabal.ui.busy import _safe_execute, run_busy
from kabal.ui.expanded_panel import FLEX_COLUMN, EisOptions, ExpandedChrome, divider, heading
from kabal.ui.plot_probe import PROBE_STYLES, PlotSizeProbe
from kabal.ui.properties_sidebar import TOGGLE_BUTTON_GROUP_CSS

TABS = ["Nyquist", "Bode", "KK", "DRT"]
#: The PlotSpec kind of each tab ("drt_overlay" has no dashboard renderer yet: its star is disabled with that reason).
_KIND_OF_TAB = {"Nyquist": "nyquist", "Bode": "bode", "KK": "kk", "DRT": "drt_overlay"}

#: Square plot: min(available width, available height); 360 px = side panel + paddings, 92 px = tab bar + paddings.
EIS_WS_PLOT_SIDE = "min(calc(100vw - 360px), calc(100vh - 92px))"

EIS_WS_WRAPPER_CSS = """
:host, :host(.kabal-eis-ws-wrapper), .kabal-eis-ws-wrapper {
  position: relative !important;
  aspect-ratio: 1 / 1 !important;
  width: min(calc(100vw - 360px), calc(100vh - 92px)) !important;
  height: min(calc(100vw - 360px), calc(100vh - 92px)) !important;
  max-width: 100% !important;
  max-height: 100% !important;
  flex: 0 0 auto !important;
  overflow: hidden !important;
  box-sizing: border-box !important;
  margin: 0 !important;
}
:host > *, .kabal-eis-ws-wrapper > * {
  position: absolute !important;
  top: 0 !important;
  left: 0 !important;
  width: 100% !important;
  height: 100% !important;
  margin: 0 !important;
  box-sizing: border-box !important;
}
:host .bk-panel-models-plotly-Plotly, :host .bk-panel-models-plotly-PlotlyPlot, :host .js-plotly-plot, :host .plot-container,
.bk-panel-models-plotly-Plotly, .bk-panel-models-plotly-PlotlyPlot, .js-plotly-plot, .plot-container {
  width: 100% !important;
  height: 100% !important;
  overflow: visible !important;
}
"""

EIS_WS_SIDE_CSS = """
:host, :host(.kabal-eis-ws-side), .kabal-eis-ws-side {
  flex: 0 0 300px !important;
  min-width: 280px !important;
  max-width: 320px !important;
  width: 300px !important;
  height: 100% !important;
  display: flex !important;
  flex-direction: column !important;
  border-right: 1px solid #e3e1dc !important;
  padding-right: 16px !important;
  box-sizing: border-box !important;
  overflow-y: auto !important;
  overflow-x: hidden !important;
  gap: 12px !important;
}
"""

EIS_WS_AREA_CSS = """
:host, :host(.kabal-eis-ws-area), .kabal-eis-ws-area {
  flex: 1 1 auto !important;
  min-width: 0 !important;
  height: 100% !important;
  display: flex !important;
  flex-direction: column !important;
  align-items: center !important;
  gap: 8px !important;
  overflow: hidden !important;
  box-sizing: border-box !important;
}
"""


def _show(box: Any, show: bool) -> None:
    """Show or hide a box that carries an inline ``display`` style (which would override ``visible``)."""
    box.visible = show
    box.styles = {**box.styles, "display": "flex" if show else "none"}


class EISWorkspace:
    """The expanded EIS workspace of one ``ExperimentView``."""

    def __init__(self, view: Any) -> None:
        self.view = view
        self.tab = "Nyquist"  # last tab used in this session
        self._open = False
        self._build_widgets()
        self.layout = self._build_layout()

    # ------------------------------------------------------------------ widgets

    def _build_widgets(self) -> None:
        v = self.view
        # ☆ of the plot of the active tab (the DRT tab has no dashboard recipe yet: the star says so)
        self.star = StarButton(lambda with_prov: v.to_plot_spec(_KIND_OF_TAB[self.tab], with_prov, source="workspace"), lambda: v.dashboard_hooks)
        v._star_buttons.append(self.star)
        # Close / ☆, Update panel box and title: the chrome shared with every other expanded view (ui/expanded_panel.py)
        self.chrome = ExpandedChrome(on_close=v.collapse_expanded_plot, star=self.star, get_edit_hooks=lambda: v.edit_hooks, title="EIS workspace")
        self.close_btn, self.title = self.chrome.close_btn, self.chrome.title_pane
        self.bridge = _make_bridge(v)
        self.probe = PlotSizeProbe(wrapper_class="kabal-eis-ws-wrapper", margin=0, width=0, height=0, styles=PROBE_STYLES)
        self.probe.param.watch(lambda e: v._on_plot_size("ws", e.new), "size")

        # tabs
        self.tab_btn = pn.widgets.RadioButtonGroup(
            name="EIS tab", options=TABS, value=self.tab, button_type="default",
            stylesheets=[TOGGLE_BUTTON_GROUP_CSS], css_classes=["kabal-eis-ws-tabs"], margin=0,
        )  # fmt: skip
        self.tab_btn.param.watch(lambda e: self.select_tab(e.new), "value")

        # shared: spectrum filter (applies to every tab, DRT views included), then the All / One / Pick selection
        self.filter_sel = pn.widgets.Select(
            name="Filter", options=list(FILTERS), value=v.eis_filter.mode, sizing_mode="stretch_width", margin=0,
            css_classes=["kabal-eis-filter"],
        )  # fmt: skip
        self.window_target = pn.widgets.TextInput(
            name="E_dc target (V)", value="" if v.eis_filter.target_V is None else f"{v.eis_filter.target_V:g}",
            placeholder="e.g. 3.45", sizing_mode="stretch_width", margin=0, css_classes=["kabal-eis-window-target"],
        )  # fmt: skip
        self.window_tol = pn.widgets.TextInput(
            name="Tolerance (± V)", value=f"{v.eis_filter.tol_V:g}", sizing_mode="stretch_width", margin=0,
            css_classes=["kabal-eis-window-tol"],
        )  # fmt: skip
        self.match_label = pn.pane.HTML(
            "", margin=0, css_classes=["kabal-eis-filter-match"], styles={"font-size": "12px", "color": "#5b5e64"},
        )  # fmt: skip
        self.filter_sel.param.watch(lambda _e: self._on_filter_widgets(), "value")
        self.window_target.param.watch(lambda _e: self._on_filter_widgets(), "value")
        self.window_tol.param.watch(lambda _e: self._on_filter_widgets(), "value")
        self.mode_btn = pn.widgets.RadioButtonGroup(
            name="Spectra", options=["All", "One", "Pick..."], value=v.eis_spectrum_mode, button_type="default",
            sizing_mode="stretch_width", stylesheets=[TOGGLE_BUTTON_GROUP_CSS],
        )  # fmt: skip
        self.prev_btn = pn.widgets.Button(name="‹", width=36, height=36, button_type="default", css_classes=["kabal-stepper-btn"])
        self.next_btn = pn.widgets.Button(name="›", width=36, height=36, button_type="default", css_classes=["kabal-stepper-btn"])
        self.stepper_label = pn.pane.HTML(
            "", margin=0, sizing_mode="stretch_width",
            styles={"min-width": "0", "white-space": "normal", "word-break": "break-word"},
        )  # fmt: skip
        self.stepper_box = pn.Row(
            self.prev_btn, self.next_btn, self.stepper_label, visible=(v.eis_spectrum_mode == "One"), sizing_mode="stretch_width",
            styles={"align-items": "center", "gap": "6px", "flex-wrap": "wrap", "min-width": "0"}, margin=0,
        )  # fmt: skip
        self.pick_input = pn.widgets.TextInput(
            placeholder="e.g. 1, 2 or 1-3", value=v.eis_pick_spec, sizing_mode="stretch_width",
            visible=(v.eis_spectrum_mode == "Pick..."), margin=0,
        )  # fmt: skip
        self.prev_btn.on_click(v._on_eis_prev)
        self.next_btn.on_click(v._on_eis_next)
        self.mode_btn.param.watch(lambda e: v._set_eis_mode(e.new), "value")
        self.pick_input.param.watch(lambda e: v._set_eis_pick(e.new), "value")

        # shared: area (the EIS options of ui/expanded_panel.py, the same widgets as the Compare view's), real size
        self.eis_opts = EisOptions(v, lambda _attr, label: run_busy(lambda: v._render_eis_plot(), label=label), v._on_save_markers)
        o = self.eis_opts
        self.area_chk, self.equal_axes_chk, self.exclude_neg_chk, self.max_z_input = o.area_chk, o.equal_axes_chk, o.exclude_neg_chk, o.max_z_input
        self.freq_mode_sel, self.custom_freq_input, self.freq_label_on_sel, self.save_markers_btn = o.freq_mode_sel, o.custom_freq_input, o.freq_label_on_sel, o.save_markers_btn
        self.real_size_toggle = pn.widgets.Checkbox(name="Real-size (8.5 cm)", value=False, css_classes=["kabal-real-size-toggle"], margin=0)
        self.real_size_toggle.param.watch(lambda _e: self._apply_size(), "value")


        # plot panes: Nyquist / Bode / KK share ``pane``; the DRT tab uses the DRT controller's pane and hint
        self.pane = pn.pane.Plotly(
            sizing_mode="stretch_both", styles={"width": "100%", "height": "100%"},
            config={"responsive": True, "scrollZoom": False, "displayModeBar": "hover"}, margin=0,
        )  # fmt: skip

    # ------------------------------------------------------------------ layout

    def _build_layout(self) -> pn.Row:
        v = self.view
        drt = v._drt_card

        self.shared_box = pn.Column(
            heading("Spectra"), self.filter_sel, self.window_target, self.window_tol, self.match_label,
            self.mode_btn, self.stepper_box, self.pick_input,
            v._kk_panel.shared_box,
            self.area_chk, self.real_size_toggle,
            sizing_mode="stretch_width", css_classes=["kabal-eis-ws-shared"], styles=FLEX_COLUMN, margin=0,
        )  # fmt: skip
        self.section_nyquist = self.eis_opts.nyquist_box
        self.section_bode = self.eis_opts.bode_box
        self.section_kk = pn.Column(
            heading("Lin-KK"), v._kk_panel.box, v._kk_summary_pane,
            sizing_mode="stretch_width", css_classes=["kabal-eis-ws-kk"], styles=FLEX_COLUMN, margin=0,
        )  # fmt: skip
        self.section_drt = pn.Column(
            heading("DRT"), drt.controls,
            sizing_mode="stretch_width", css_classes=["kabal-eis-ws-drt"], styles=FLEX_COLUMN, margin=0,
        )  # fmt: skip
        self.sections = {"Nyquist": self.section_nyquist, "Bode": self.section_bode, "KK": self.section_kk, "DRT": self.section_drt}

        side = self.chrome.build(
            self.shared_box, divider(),
            self.section_nyquist, self.section_bode, self.section_kk, self.section_drt, self.bridge, self.probe,
            extra_css=["kabal-eis-ws-side"], stylesheets=[EIS_WS_SIDE_CSS],
        )  # fmt: skip
        self.side_panel = side

        self.wrapper = pn.Column(
            self.pane, drt.hint, drt.pane,
            css_classes=["kabal-expanded-plot-wrapper", "kabal-eis-ws-wrapper"], stylesheets=[EIS_WS_WRAPPER_CSS],
            styles=self._wrapper_styles(real_size=False), margin=0,
        )  # fmt: skip
        self.plot_area = pn.Column(
            self.tab_btn, self.wrapper,
            css_classes=["kabal-expanded-plot-area", "kabal-eis-ws-area"], stylesheets=[EIS_WS_AREA_CSS],
            styles={"flex": "1 1 auto", "min-width": "0", "height": "100%", "display": "flex", "flex-direction": "column",
                    "align-items": "center", "gap": "8px", "overflow": "hidden", "box-sizing": "border-box"},
            sizing_mode="stretch_both", margin=0,
        )  # fmt: skip
        self._apply_tab_visibility()
        return pn.Row(
            side, self.plot_area, sizing_mode="stretch_both", margin=0,
            styles={"display": "flex", "flex-direction": "row", "gap": "20px", "width": "100%", "height": "100%", "min-width": "0"},
        )  # fmt: skip

    @staticmethod
    def _wrapper_styles(real_size: bool) -> dict[str, str]:
        side = "321px" if real_size else EIS_WS_PLOT_SIDE
        return {
            "position": "relative", "aspect-ratio": "1 / 1", "width": side, "height": side, "max-width": "100%", "max-height": "100%",
            "flex": "0 0 auto", "overflow": "hidden", "box-sizing": "border-box", "margin": "0",
        }

    # ------------------------------------------------------------------ state changes from the widgets

    def _apply_size(self) -> None:
        self.wrapper.styles = self._wrapper_styles(real_size=bool(self.real_size_toggle.value))
        run_busy(lambda: self.view._render_eis_plot(), label="Updating layout…")

    # ------------------------------------------------------------------ spectrum filter

    def _read_filter(self) -> SpectrumFilter:
        """Filter described by the widgets (an unreadable number keeps the previous value)."""
        old = self.view.eis_filter

        def _num(text: str, fallback: float | None) -> float | None:
            text = (text or "").strip().replace(",", ".")
            if not text:
                return None
            try:
                return float(text)
            except ValueError:
                return fallback

        tol = _num(self.window_tol.value, old.tol_V)
        return SpectrumFilter(self.filter_sel.value, _num(self.window_target.value, old.target_V), abs(tol) if tol else old.tol_V)

    def _on_filter_widgets(self) -> None:
        if self.view._updating_view_controls:
            return
        self.view._set_eis_filter(self._read_filter())

    def sync_filter_widgets(self) -> None:
        """Copy the filter state into its widgets and refresh the ``N spectra match`` feedback."""
        f = self.view.eis_filter
        self.filter_sel.value = f.mode
        self.window_target.value = "" if f.target_V is None else f"{f.target_V:g}"
        self.window_tol.value = f"{f.tol_V:g}"
        window = f.mode == "Potential window"
        self.window_target.visible = window
        self.window_tol.visible = window
        v = self.view
        if f.mode == "All" or not v.eis_spectra:
            text = ""
        elif window and f.target_V is None:
            text = "Enter the target E_dc (V)"
        else:
            text = match_text(len(filter_spectra(v.eis_spectra, v._eis_derived_labels, f)))
        self.match_label.object = text
        self.match_label.visible = bool(text)

    # ------------------------------------------------------------------ tabs

    def is_open_on(self, tab: str) -> bool:
        """True when the workspace is open and shows ``tab``."""
        return self._open and self.tab == tab

    @property
    def is_open(self) -> bool:
        return self._open

    def select_tab(self, tab: str) -> None:
        """Show ``tab`` (remembered for the session); renders what the tab needs."""
        if tab not in TABS:
            raise ValueError(f"Unknown EIS tab {tab!r}")
        self.tab = tab
        self.view.eis_tab = tab
        if self.tab_btn.value != tab:
            self.tab_btn.value = tab  # re-enters here once with the same tab (no-op below)
            return
        self._apply_tab_visibility()
        if not self._open:
            return
        self.star.refresh()
        if tab == "DRT":
            self.view._drt_card.refresh()
        else:
            run_busy(lambda: self.view._render_eis_plot(), label=f"Rendering {tab} plot…")

    def _apply_tab_visibility(self) -> None:
        drt = self.view._drt_card
        drt.active = self.tab == "DRT"

        def _ui() -> None:
            for name, box in self.sections.items():
                _show(box, name == self.tab)
            self.pane.visible = self.tab != "DRT"
            drt.sync_visibility()
            self.sync_visibility()

        _safe_execute(_ui)

    def sync_visibility(self) -> None:
        """Marker sub-controls follow the marker mode."""
        self.eis_opts.sync_visibility()

    def sync_from_state(self) -> None:
        """Copy the view state into every widget (the view is the one source of truth)."""
        v = self.view
        v._updating_view_controls = True
        try:
            self.mode_btn.value = v.eis_spectrum_mode
            self.pick_input.value = v.eis_pick_spec
            self.sync_filter_widgets()
            self.eis_opts.sync_from_host()
            if self.tab_btn.value != self.tab:
                self.tab_btn.value = self.tab
        finally:
            v._updating_view_controls = False
        self.stepper_box.visible = v.eis_spectrum_mode == "One"
        self.pick_input.visible = v.eis_spectrum_mode == "Pick..."
        self.sync_visibility()

    # ------------------------------------------------------------------ open / close

    def open(self, tab: str | None = None) -> None:
        """Open the workspace on ``tab`` (default: the last tab used)."""
        if tab is not None:
            if tab not in TABS:
                raise ValueError(f"Unknown EIS tab {tab!r}")
            self.tab = tab
        self.view.eis_tab = self.tab
        self.view._init_workspace_from_card()
        self._open = True
        self.bridge.active = True
        self.sync_from_state()
        self.view._open_eis_workspace()
        self._apply_tab_visibility()
        self.view._sync_eis_stepper_labels()
        if self.tab == "DRT":
            self.view._drt_card.refresh()
        self.view._render_eis_plot()

    def close(self) -> None:
        self._open = False
        self.bridge.active = False
        self.view._drt_card.active = False


def _make_bridge(view: Any) -> Any:
    """Own Esc bridge of the workspace (a ReactiveHTML model must live in exactly one layout)."""
    from kabal.ui.experiment_view import ExpandBridge

    bridge = ExpandBridge()
    bridge.param.watch(view._on_expand_close_event, "close_trigger")
    return bridge
